"""What a session is doing right now, read from the tail of its transcript.

A transcript is append-only and can run to megabytes; the part that says what a session
is doing *now* is its last few kilobytes. So :func:`read_activity` reads from the end,
widening the window only until it has seen one human prompt, and reports what it found:
what the session was last asked, what it last said, the tools it ran most recently, the
tool call that has not returned yet, and -- the case a monitor exists for -- a question it
has put to its human that nobody has answered.

What the transcript's *content* means is :mod:`openloops.transcripts`'s business -- which
``user`` line is a person speaking and which is tooling, what the assistant's last words
were, whether the turn ended -- and :func:`openloops.transcripts.parse_session` is called
on the tail rather than that logic being written a second time. What this module adds is
the tool-level view that a dated digest has no use for and a live monitor cannot do
without.

:func:`read_turns` is the deep path. It reads the whole file and pages backwards through
turns, for when the tail did not carry enough context and the alternative is spending a
turn of the watched session's own context asking it.

Reading a tail is the roster's main cost: a machine with eighty sessions spent twenty
seconds of CPU a minute re-reading transcripts that had not changed. ``cache=`` on
:func:`read_activity` (:func:`dflt_cache`, one JSON file per transcript under
``data_dir()/activity/``) keeps what a tail said until the file changes: its size,
modification time, inode or last :data:`TAIL_PROBE` bytes. A transcript is append-only,
so any new record changes at least its size. Off by default; the readers that sweep many
idle sessions (the roster, the reaper) pass it.

>>> read_activity('/nonexistent-file-for-doctest').last_user_prompt
''
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import os
import re
import threading
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import asdict, dataclass
from pathlib import Path

from openloops.transcripts import parse_session

from crowsnest.jsonl import loads as _loads

__all__ = [
    "QUESTION_TOOL",
    "RECENT_TOOLS",
    "TAIL_BYTES",
    "Activity",
    "Turn",
    "armed_tasks",
    "describe_tool",
    "dflt_cache",
    "load_records",
    "read_activity",
    "read_turns",
    "tail_records",
]

#: How much of the file's end is read first. A turn of tool calls is a few kilobytes; a
#: quarter megabyte covers the last several turns of nearly every session and costs a
#: few milliseconds. The window doubles until it holds a human prompt.
TAIL_BYTES = 256 * 1024

#: How many recent tool calls an :class:`Activity` carries.
RECENT_TOOLS = 6

#: Bump when :class:`Activity` or how it is read changes: every cached reading is then
#: read again once.
CACHE_VERSION = 1

#: How many bytes of a transcript's end go into its cache stamp, so a rewrite that kept
#: the size and landed within the file system's timestamp granularity is still seen.
TAIL_PROBE = 4096

#: The tool Claude Code uses to put a structured question to its human. A call to it with
#: no result yet is a session waiting on a person.
QUESTION_TOOL = "AskUserQuestion"

#: Which input field best says what a tool call was about, first match wins. A
#: ``description`` is written for a human; a path or a target is the next best thing.
_ARG_KEYS = (
    "description",
    "file_path",
    "path",
    "pattern",
    "to",
    "query",
    "url",
    "prompt",
    "command",
    "message",
)
_PATH_KEYS = ("file_path", "path")
_ARG_LIMIT = 80


def _parse_lines(data: bytes, *, loads: Callable = _loads) -> list[dict]:
    """The objects among ``data``'s JSON lines; a blank or unreadable line is skipped.

    ``loads`` decodes one line (bytes) and raises ``ValueError`` for one it cannot read;
    the default is orjson where it agrees with ``json.loads`` (:mod:`crowsnest.jsonl`).
    """
    records = []
    for line in data.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            records.append(rec)
    return records


def load_records(path: str | Path, *, loads: Callable = _loads) -> list[dict]:
    """Every record in a transcript, tolerating blank and malformed lines."""
    try:
        return _parse_lines(Path(path).read_bytes(), loads=loads)
    except OSError:
        return []


def _has_prompt(records: list[dict]) -> bool:
    return bool(parse_session(records).last_user_prompt)


def tail_records(
    path: str | Path,
    *,
    tail_bytes: int = TAIL_BYTES,
    enough: Callable[[list[dict]], bool] = _has_prompt,
    loads: Callable = _loads,
) -> tuple[list[dict], bool]:
    """The records in the last ``tail_bytes`` of a transcript, widening until ``enough``.

    Returns the records and whether the window reached the start of the file. The first
    line of a window that starts mid-file is a fragment and is dropped.

    >>> tail_records('/nonexistent-file-for-doctest')
    ([], True)
    """
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError:
        return [], True
    window = max(1, tail_bytes)
    while True:
        start = max(0, size - window)
        try:
            with path.open("rb") as f:
                f.seek(start)
                data = f.read()
        except OSError:
            return [], True
        if start > 0:
            data = data.partition(b"\n")[2]
        records = _parse_lines(data, loads=loads)
        if start == 0 or enough(records):
            return records, start == 0
        window *= 2


def _blocks(record: dict) -> list[dict]:
    content = (record.get("message") or {}).get("content")
    if isinstance(content, list):
        return [b for b in content if isinstance(b, dict)]
    return []


def _stamp(record: dict) -> str:
    return str(record.get("timestamp") or "")


def _main_thread(records: list[dict]) -> list[dict]:
    return sorted((r for r in records if not r.get("isSidechain")), key=_stamp)


def describe_tool(name: str, inputs: dict | None, *, limit: int = _ARG_LIMIT) -> str:
    """One line naming a tool call: the tool, and the argument that says what it did.

    >>> describe_tool('Bash', {'command': 'ls -la', 'description': 'List files'})
    'Bash: List files'
    >>> describe_tool('Read', {'file_path': '/a/b/c.py'})
    'Read: c.py'
    >>> describe_tool('AskUserQuestion', {'questions': [{'question': 'Ship it?'}]})
    'AskUserQuestion: Ship it?'
    >>> describe_tool('ListAgents', {})
    'ListAgents'
    """
    inputs = inputs if isinstance(inputs, dict) else {}
    arg = ""
    if name == QUESTION_TOOL:
        questions = inputs.get("questions") or []
        first = questions[0] if questions and isinstance(questions[0], dict) else {}
        arg = str(first.get("question") or "")
    else:
        for key in _ARG_KEYS:
            value = inputs.get(key)
            if isinstance(value, str) and value.strip():
                arg = Path(value).name if key in _PATH_KEYS else value
                break
    arg = " ".join(arg.split())
    if len(arg) > limit:
        arg = arg[: limit - 1].rstrip() + "…"
    return f"{name}: {arg}" if arg else name


def _tool_calls(records: list[dict]) -> tuple[list[tuple[str, str, dict]], set[str]]:
    """Every tool call on the main thread in order, and the ids that got a result."""
    calls: list[tuple[str, str, dict]] = []
    answered: set[str] = set()
    for rec in records:
        if rec.get("type") == "assistant":
            for b in _blocks(rec):
                if b.get("type") == "tool_use":
                    calls.append(
                        (
                            str(b.get("id") or ""),
                            str(b.get("name") or ""),
                            b.get("input") or {},
                        )
                    )
        elif rec.get("type") == "user":
            for b in _blocks(rec):
                if b.get("type") == "tool_result" and b.get("tool_use_id"):
                    answered.add(str(b["tool_use_id"]))
    return calls, answered


@dataclass(frozen=True)
class Activity:
    """What one session is doing, as its transcript tail reads. Flat and JSON-shaped.

    ``in_flight`` lists tool calls with no result yet, oldest first: normally one, several
    when calls were issued in parallel. ``pending_question`` is the first question of an
    in-flight :data:`QUESTION_TOOL` call -- a session waiting on a person.
    ``tail_complete`` says whether the window reached the start of the file, which is what
    makes the difference between "no prompt in the tail" and "no prompt at all".
    ``tail_turns`` is how many human prompts the window held: the session's turn count
    when ``tail_complete`` is true, and a floor otherwise. ``locators`` are the typed
    references openloops found in the window -- issues, pull requests -- each a dict with
    ``type``, ``url`` and ``text``, oldest first.
    """

    session_id: str = ""
    last_event_at: str = ""
    last_user_prompt: str = ""
    last_prompt_at: str = ""
    last_assistant_text: str = ""
    last_text_at: str = ""
    recent_tools: tuple[str, ...] = ()
    in_flight: tuple[str, ...] = ()
    pending_question: str = ""
    turn_open: bool = False
    errored: bool = False
    git_branch: str = ""
    tail_complete: bool = True
    tail_turns: int = 0
    locators: tuple[dict, ...] = ()

    def as_dict(self) -> dict:
        """The activity as a plain dict."""
        return asdict(self)


class _JsonFiles(MutableMapping):
    """One JSON file per key under ``root``, written atomically; a file it cannot read is
    a missing key, and a write that fails is dropped (a cache never fails its reader)."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def __getitem__(self, key: str) -> dict:
        try:
            got = json.loads(self._path(key).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise KeyError(key) from exc
        if not isinstance(got, dict):
            raise KeyError(key)
        return got

    def __setitem__(self, key: str, value: dict) -> None:
        target = self._path(key)
        tmp = target.with_name(f".{key}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, target)
        except OSError:
            return

    def __delitem__(self, key: str) -> None:
        try:
            self._path(key).unlink()
        except FileNotFoundError as exc:
            raise KeyError(key) from exc

    def __iter__(self):
        return (p.stem for p in self.root.glob("*.json"))

    def __len__(self) -> int:
        return sum(1 for _ in self)


def dflt_cache() -> MutableMapping:
    """The tail cache :func:`read_activity` keeps when asked: ``data_dir()/activity/``."""
    from crowsnest.paths import data_dir

    return _JsonFiles(data_dir() / "activity")


def _stamp_of(path: Path, *, extra: tuple) -> list | None:
    """What the cached reading of ``path`` must match: the file's identity, size, time and
    last bytes, with the reading's own parameters (``extra``); ``None`` when unreadable."""
    try:
        with path.open("rb") as f:
            st = os.fstat(f.fileno())
            f.seek(max(0, st.st_size - TAIL_PROBE))
            probe = hashlib.sha1(f.read(TAIL_PROBE)).hexdigest()
    except OSError:
        return None
    return [CACHE_VERSION, *extra, st.st_ino, st.st_size, st.st_mtime_ns, probe]


@functools.lru_cache(maxsize=1)
def _reader_version() -> str:
    """openloops' installed version: its parser decides what a tail says, so a new one
    reads every cached tail again."""
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("openloops")
    except PackageNotFoundError:
        return ""


def _from_doc(doc: dict) -> Activity:
    """An :class:`Activity` from its cached dict (JSON made its tuples lists)."""
    doc = dict(doc)
    for key in ("recent_tools", "in_flight", "locators"):
        doc[key] = tuple(doc.get(key) or ())
    return Activity(**doc)


def read_activity(
    path: str | Path,
    *,
    session_id: str = "",
    tail_bytes: int = TAIL_BYTES,
    recent: int = RECENT_TOOLS,
    cache: MutableMapping | None = None,
) -> Activity:
    """Read the tail of a transcript into an :class:`Activity`.

    Costs the watched session nothing: the file is opened read-only and the session is
    never signalled, messaged or otherwise made aware.

    ``cache`` (a mapping of key to ``{"stamp", "activity"}``, :func:`dflt_cache`) answers
    from an earlier reading while the file is unchanged, and keeps each new one; ``None``
    (the default) reads every time.
    """
    if cache is None:
        return _read_activity(
            path, session_id=session_id, tail_bytes=tail_bytes, recent=recent
        )
    where = Path(path)
    params = (_reader_version(), session_id, tail_bytes, recent)
    stamp = _stamp_of(where, extra=params)
    key = hashlib.sha1(json.dumps([str(where), *params[1:]]).encode("utf-8")).hexdigest()
    if stamp is not None:
        try:
            doc = cache[key]
            if doc.get("stamp") == stamp:
                return _from_doc(doc["activity"])
        except (KeyError, TypeError, ValueError):
            pass
    act = _read_activity(
        where, session_id=session_id, tail_bytes=tail_bytes, recent=recent
    )
    if stamp is not None and stamp == _stamp_of(where, extra=params):
        # Kept only when the file did not change while it was read; a cache that cannot
        # keep is no cache, never a failed read.
        with contextlib.suppress(Exception):
            cache[key] = {"stamp": stamp, "activity": act.as_dict()}
    return act


def _read_activity(
    path: str | Path,
    *,
    session_id: str = "",
    tail_bytes: int = TAIL_BYTES,
    recent: int = RECENT_TOOLS,
) -> Activity:
    """:func:`read_activity` without a cache."""
    records, complete = tail_records(path, tail_bytes=tail_bytes)
    main = _main_thread(records)
    session = parse_session(main, key=session_id)
    calls, answered = _tool_calls(main)
    in_flight = [
        (name, inputs) for call_id, name, inputs in calls if call_id not in answered
    ]
    question = next((describe_tool(n, i) for n, i in in_flight if n == QUESTION_TOOL), "")
    stamps = [_stamp(r) for r in main if _stamp(r)]
    return Activity(
        session_id=session.key or session_id,
        last_event_at=max(stamps) if stamps else "",
        last_user_prompt=session.last_user_prompt,
        last_prompt_at=session.last_prompt_at,
        last_assistant_text=session.last_assistant_text,
        last_text_at=session.last_turn_at,
        recent_tools=tuple(describe_tool(n, i) for _, n, i in calls[-recent:])
        if recent
        else (),
        in_flight=tuple(describe_tool(n, i) for n, i in in_flight),
        pending_question=question.partition(": ")[2] if question else "",
        turn_open=session.ended_mid_turn,
        errored=session.ended_with_error,
        git_branch=session.git_branch,
        tail_complete=complete,
        tail_turns=session.turn_count,
        locators=tuple(loc.as_dict() for loc in session.locators),
    )


@dataclass(frozen=True)
class Turn:
    """One exchange: a human prompt, what the assistant did, and its last words.

    ``texts`` is everything it wrote in the turn, oldest first, ``reply`` (its last words)
    included: a long turn often answers first and then works on, so an answer may stand
    in any of them.
    """

    index: int
    prompt: str
    prompt_at: str
    reply: str
    reply_at: str
    tools: tuple[str, ...]
    texts: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        """The turn as a plain dict."""
        return asdict(self)


def _opens_a_turn(record: dict) -> bool:
    """A ``user`` record that could be a human prompt: not a tool result, not injected."""
    if (
        record.get("type") != "user"
        or record.get("isMeta")
        or record.get("isCompactSummary")
    ):
        return False
    return not any(b.get("type") == "tool_result" for b in _blocks(record))


def _turn_chunks(records: list[dict]) -> list[list[dict]]:
    """Split main-thread records at each human prompt.

    A ``user`` record that opens a chunk but carries no human text once its tooling
    wrappers are stripped -- a system reminder, a task notification -- was not a turn, and
    its chunk is folded into the turn before it. That judgement is
    :func:`openloops.transcripts.parse_session`'s, made on the chunk, not repeated here.
    """
    chunks: list[list[dict]] = [[]]
    for rec in records:
        if _opens_a_turn(rec):
            chunks.append([rec])
        else:
            chunks[-1].append(rec)
    turns: list[list[dict]] = []
    for chunk in chunks:
        if chunk and parse_session(chunk).last_user_prompt:
            turns.append(chunk)
        elif turns:
            turns[-1].extend(chunk)
    return turns


def _texts(records: list[dict]) -> tuple[str, ...]:
    """What the assistant wrote in ``records``, one per record that holds text."""
    out = []
    for record in records:
        if record.get("type") != "assistant":
            continue
        content = (record.get("message") or {}).get("content")
        said = [content] if isinstance(content, str) else []
        said += [b.get("text") for b in _blocks(record) if b.get("type") == "text"]
        text = "\n\n".join(t.strip() for t in said if isinstance(t, str) and t.strip())
        if text:
            out.append(text)
    return tuple(out)


def read_turns(
    path: str | Path,
    *,
    last: int = 5,
    before: int | None = None,
) -> list[Turn]:
    """The last ``last`` turns of a transcript, oldest first; ``before=N`` pages back.

    Reads the whole file. This is the deep path, taken on request when the tail did not
    carry enough context -- still cheaper than a turn of the watched session's own.
    """
    chunks = _turn_chunks(_main_thread(load_records(path)))
    turns = []
    for index, chunk in enumerate(chunks, start=1):
        session = parse_session(chunk)
        calls, _ = _tool_calls(chunk)
        turns.append(
            Turn(
                index=index,
                prompt=session.last_user_prompt,
                prompt_at=session.last_prompt_at,
                reply=session.last_assistant_text,
                reply_at=session.last_turn_at,
                tools=tuple(describe_tool(n, i) for _, n, i in calls),
                texts=_texts(chunk),
            )
        )
    if before is not None:
        turns = [t for t in turns if t.index < before]
    return turns[-last:] if last > 0 else turns


# --------------------------------------------------------------------------------------
# Watchers still armed (#347): what a kill took from a session that looked idle

#: What a ``Monitor`` runs for when its call names no ``timeout_ms``, and at most: Claude
#: Code caps it at 30 minutes, so a monitor launched earlier than that has ended. A
#: ``persistent`` one has no deadline: it runs until stopped or the session ends.
MONITOR_DFLT_MS = 300_000
MONITOR_MAX_MS = 1_800_000

#: How far before a transcript's last record :func:`armed_tasks` looks for a launch.
ARMED_LOOK_BACK_S = 24 * 3600.0

#: The calls that end a background task by its id (``TaskStop``; older names before it).
_STOPS = ("TaskStop", "KillShell", "KillBash")
#: A launch that started confirms it in its result, naming its task: ``... in background
#: with ID: X`` (a shell command), ``Monitor started (task X, ...`` or ``agentId: X`` (an
#: agent sent to the background). A launch refused or failed names none.
_TASK_ID = re.compile(r"(?:with ID:|\(task|agentId:)\s+([A-Za-z0-9_-]+)")
_NOTICE = ("<task-notification>", "</task-notification>")
_NOTICE_IDS = re.compile(r"<(?:task-id|tool-use-id)>([^<]*)</")
_NOTICE_STATUS = re.compile(r"<status>([^<]*)</")
#: The records a notification reaches the session in (never the API request copies).
_NOTICE_RECORDS = ("user", "attachment", "queue-operation")


def _epoch(record: dict) -> float:
    from datetime import datetime, timezone

    stamp = _stamp(record)
    if not stamp:
        return 0.0
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if when.tzinfo is None:  # a stamp without a zone is the transcript's UTC
        when = when.replace(tzinfo=timezone.utc)
    return when.timestamp()


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(b.get("text") or "") for b in content if isinstance(b, dict))
    return ""


def _flag(value) -> bool:
    """A call's ``run_in_background``: ``true``, or the string ``"true"`` some write."""
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _timeout_s(value) -> float:
    """A monitor's ``timeout_ms`` in seconds, a number or a numeric string, capped as
    Claude Code caps it; the default when it cannot be read."""
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            value = None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        value = MONITOR_DFLT_MS
    return min(value, MONITOR_MAX_MS) / 1000


def started_task(content) -> str:
    """The id of the background task a tool result says it left running, else ``""``.

    >>> started_task("Command running in background with ID: b1x. Output is in f")
    'b1x'
    """
    found = _TASK_ID.search(_result_text(content))
    return found.group(1) if found else ""


def ended_tasks(record: Mapping) -> list[str]:
    """The task and call ids that a record's ``<task-notification>`` says have ended: one
    with a ``<status>`` that is not ``running`` (a monitor's events carry none; one notice
    may name several). Only its ids are read, never a command's output."""
    if record.get("type") not in _NOTICE_RECORDS:
        return []
    text = json.dumps(
        [record.get("message"), record.get("attachment"), record.get("content")]
    )
    ended: list[str] = []
    opens, closes = _NOTICE
    for before in text.split(closes)[:-1]:  # no regex: slow on many that never close
        notice = before.partition(opens)[2]
        status = _NOTICE_STATUS.search(notice)
        if status and status.group(1).strip() not in ("", "running"):
            ended += [i for i in _NOTICE_IDS.findall(notice) if i]
    return ended


def armed_tasks(
    path: str | Path,
    *,
    look_back_s: float = ARMED_LOOK_BACK_S,
    loads: Callable = _loads,
    since: float | None = None,
) -> list[dict]:
    """The background tasks a transcript's session left armed: ``[{tool, description,
    task_id, at}]``, oldest first. For a session whose process is gone, these are the
    watchers that died with it (#347): a lookout's ``crowsnest watch`` under ``Monitor``,
    a paced loop's background wait, a subagent sent to the background.

    A launch is a main-thread ``Monitor``, a call with ``run_in_background`` (``true`` or
    ``"true"``), or an ``Agent``, within ``look_back_s`` of the transcript's last record,
    whose result confirms it started by naming its task (:data:`_TASK_ID`): a launch
    refused by a hook or a permission rule, or failed, never started. It has ended when
    a ``<task-notification>`` naming its task id or call id carries a ``<status>`` (a
    monitor's events carry none; one notice may stop several tasks), when ``TaskStop``
    names its task, or, for a monitor, when its ``timeout_ms`` (capped at
    :data:`MONITOR_MAX_MS`) ran out before the last record. Only record metadata is read:
    tool names, ids, timestamps, and the description a call gave itself; never a
    command's output. A transcript that cannot be read has nothing armed.

    With ``since`` (an epoch), launches before it are ignored: a resume appends to the same
    transcript, and what an earlier process armed died with it, so a caller that knows when
    the process began says so (#477). The event log's records carry no process start, so
    its fallback reads the whole look-back.

    A shell command left running counts whatever it was (a wait, a dev server): the list
    says what each was, by its description.

    >>> armed_tasks('/nonexistent-file-for-doctest')
    []
    """

    def reaches(records: list[dict]) -> bool:
        stamps = [t for r in records if (t := _epoch(r))]
        return bool(stamps) and min(stamps) <= max(stamps) - look_back_s

    records, _ = tail_records(path, enough=reaches, loads=loads)
    main = sorted(
        (r for r in records if not r.get("isSidechain") and _epoch(r)), key=_epoch
    )
    if not main:
        return []
    last = _epoch(main[-1])
    launched: dict[str, dict] = {}  # call id -> the task it started, once confirmed
    ended: set[str] = set()  # call ids and task ids
    for record in main:
        at = _epoch(record)
        for block in _blocks(record):
            if block.get("type") == "tool_use":
                name = str(block.get("name") or "")
                inputs = block.get("input")
                inputs = inputs if isinstance(inputs, dict) else {}
                if name in _STOPS:
                    ended.add(str(inputs.get("task_id") or inputs.get("shell_id") or ""))
                    continue
                if name not in ("Monitor", "Agent") and not _flag(
                    inputs.get("run_in_background")
                ):
                    continue
                if at < last - look_back_s or (since and at < since):
                    continue
                launched[str(block.get("id") or "")] = {
                    "tool": name,
                    "description": " ".join(str(inputs.get("description") or "").split())[
                        :200
                    ],
                    "task_id": "",
                    "background": _flag(inputs.get("run_in_background")),
                    "at": _stamp(record),
                    # a persistent monitor runs until stopped or the session ends:
                    # Claude Code ignores its timeout_ms (#477)
                    "until": at + _timeout_s(inputs.get("timeout_ms"))
                    if name == "Monitor" and not _flag(inputs.get("persistent"))
                    else None,
                }
            elif block.get("type") == "tool_result":
                task = launched.get(str(block.get("tool_use_id") or ""))
                if task is not None and not task["task_id"] and not block.get("is_error"):
                    said = _result_text(block.get("content"))
                    found = _TASK_ID.search(said)
                    # an agent's report in the foreground names its id too: only one
                    # sent to the background is a task that outlives the call
                    if task["tool"] == "Agent" and not (
                        task["background"] or "async agent" in said.casefold()
                    ):
                        found = None
                    task["task_id"] = found.group(1) if found else ""
        ended.update(ended_tasks(record))
    return [
        {k: task[k] for k in ("tool", "description", "task_id", "at")}
        for call, task in launched.items()
        if task["task_id"]  # it started
        and call not in ended
        and task["task_id"] not in ended
        and (task["until"] is None or task["until"] > last)
    ]
