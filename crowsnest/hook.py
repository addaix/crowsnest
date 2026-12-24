"""The push half of the stream: what Claude Code's own hooks tell crowsnest.

:mod:`crowsnest.watch` learns things by polling the registry, which is honest but late
and vague: it can see that a session went from ``busy`` to ``idle``, seconds after the
fact, and has to read a transcript to guess why. Claude Code already knows both, exactly
and immediately, and will say so: a ``Stop`` hook fires the moment a turn ends, and a
``Notification`` hook fires the moment a session wants its human -- a permission prompt,
a question, an idle nudge -- with the message in hand.

So crowsnest offers itself as one line on each of those hooks::

    "Stop":         [{"hooks": [{"type": "command", "command": "crowsnest hook stop"}]}]
    "Notification": [{"hooks": [{"type": "command", "command": "crowsnest hook notification"}]}]

(``crowsnest init`` is what actually writes those into ``~/.claude/settings.json``; this
module is only what they call.)

:func:`handle` does two things and no more. It appends one JSON line to the event log --
``<data dir>/events.jsonl``, which :func:`crowsnest.watch.events` tails -- and, on a
stop, writes the two *mechanical* ledger fields, ``last asked`` and ``last said``, from
the transcript tail. It writes nothing a human or the session would have had to think
about: :mod:`crowsnest.ledger` says why. A stop whose final message asks the person for
something (read as a ledger's "for <person>" sections are,
:func:`crowsnest.triage.asks_in`) adds a second line, ``ask``, so a watcher that only
listens for loud kinds still hears it (#141). With ``[wait_push]`` on, a notification that
a session waits for its person is also pushed to their phone (:mod:`crowsnest.waitpush`).

**It runs inside somebody else's session, so it may not fail and may not be slow.** Every
error is swallowed into one line in ``<data dir>/hook.log`` and reported in the returned
dict; the caller (``crowsnest hook``) prints nothing and exits 0 whatever happens. The
work is one registry listing and one transcript tail: measured at 3.4 ms on a 1.5 MB
transcript, and ``tests/test_hook.py`` holds it under 100 ms.

What that measurement leaves out is the process. ``crowsnest hook stop`` end to end was
375 ms on the machine this was written on, of which 223 ms was starting Python at all and
about 120 ms was importing ``openloops`` (and its ``dol``) for the transcript reader. If
that ever needs to come down, the lever is importing ``openloops.transcripts`` inside
:func:`crowsnest.activity.read_activity` rather than at the top of the module, which would
take the notification path -- the one that has a human waiting at the end of it -- down to
the interpreter's own floor. It has not been spent, because a third of a second at the end
of a turn that took thirty seconds is not what anyone is waiting for.

Which payload fields this relies on, of the ones the hooks reference documents
(https://code.claude.com/docs/en/hooks) -- all of them optional here, because a payload
that is missing one must still produce an event:

- ``session_id`` -- the key the registry is looked up by, for the session's name.
- ``cwd`` -- the fallback for the project name when the registry has no record.
- ``transcript_path`` -- read (tail only) on ``stop``, for what the session was last asked.
- ``last_assistant_message`` (``Stop``) -- the turn's final text, used verbatim when
  present so the common case needs nothing from the transcript.
- ``message`` and ``notification_type`` (``Notification``) -- what the session wants and
  which kind of wanting it is.

>>> import os, tempfile
>>> where = tempfile.mkdtemp()
>>> done = handle(
...     'notification',
...     {'session_id': 'abc12345', 'cwd': '/w/demo',
...      'message': 'Claude needs your permission to use Bash',
...      'notification_type': 'permission_prompt'},
...     home='/nonexistent-dir-for-doctest',
...     events_path=os.path.join(where, 'events.jsonl'),
... )
>>> done['ok'], done['record']['name'], done['record']['project']
(True, 'abc12345', 'demo')
>>> done['record']['detail']
'Claude needs your permission to use Bash'
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from crowsnest.activity import Activity, read_activity
from crowsnest.ledger import record_session, stamped, update_ledger
from crowsnest.paths import data_dir
from crowsnest.registry import LiveSession, claude_home, live_sessions

__all__ = [
    "DETAIL_LIMIT",
    "EVENTS",
    "EVENTS_FILENAME",
    "LOG_FILENAME",
    "MAX_EVENT_BYTES",
    "MAX_LOG_BYTES",
    "append_event",
    "events_path",
    "handle",
    "log_failure",
    "log_path",
    "rotate",
]

#: The event log's name under the data directory. One JSON object per line, append-only.
EVENTS_FILENAME = "events.jsonl"

#: Where a swallowed error goes, so that "the hook did nothing" is a question with an answer.
LOG_FILENAME = "hook.log"

#: The hook events crowsnest does something with. Any other event name is still logged as
#: an event line -- a new hook wired up by a hopeful user costs nothing and breaks nothing.
EVENTS = ("stop", "notification")

#: How much of a message or a final text an event line and a ledger field carry. The
#: transcript has the rest; these two files are meant to stay scannable.
DETAIL_LIMIT = 400

#: When the event log passes this, it is renamed with the time and a new one is started.
MAX_EVENT_BYTES = 4 * 1024 * 1024

#: The same, for the error log, which should never come near it.
MAX_LOG_BYTES = 256 * 1024


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _one_line(text: str, limit: int = DETAIL_LIMIT) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# --------------------------------------------------------------------------------------
# Where crowsnest's two written files are


def _events(path: str | Path | None = None) -> Path:
    return Path(path).expanduser() if path else data_dir() / EVENTS_FILENAME


def events_path(path: str | Path | None = None) -> Path:
    """The event log: ``path`` when given, else ``<data dir>/events.jsonl``.

    Spelled out here rather than in :mod:`crowsnest.paths` because the module that writes
    a kind of data owns where that kind of data goes; ``paths`` owns only the root.
    """
    return _events(path)


def log_path(path: str | Path | None = None) -> Path:
    """The hook's own error log: ``path`` when given, else ``<data dir>/hook.log``."""
    return Path(path).expanduser() if path else data_dir() / LOG_FILENAME


def rotate(path: str | Path, *, max_bytes: int = MAX_EVENT_BYTES) -> Path | None:
    """Rename an oversized log out of the way; return where it went, or ``None``.

    Simple on purpose: the retired file keeps its name plus the time it was retired, and
    nothing prunes it. A reader that remembers an offset sees the inode change and starts
    again at the beginning of the new file, which is what
    :func:`crowsnest.watch.tail_events` does.
    """
    path = Path(path)
    try:
        if path.stat().st_size <= max_bytes:
            return None
        stamp = time.strftime("%Y%m%dT%H%M%S")
        retired = path.with_name(f"{path.stem}-{stamp}{path.suffix}")
        nth = 0  # a second is coarse; two rotations inside one must not eat each other
        while retired.exists():
            nth += 1
            retired = path.with_name(f"{path.stem}-{stamp}-{nth}{path.suffix}")
        os.replace(path, retired)
    except OSError:
        return None
    return retired


def _as_cloudevents() -> bool:
    """Whether ``[event_log] cloudevents`` is on; a config that cannot be read never costs
    the line."""
    from crowsnest.config import event_log_settings

    try:
        return event_log_settings().cloudevents
    except Exception:  # noqa: BLE001 -- whoever reads that table says what is wrong with it
        return False


def append_event(
    record: dict,
    *,
    events_path: str | Path | None = None,
    max_bytes: int = MAX_EVENT_BYTES,
    cloudevents: bool | None = None,
) -> Path:
    """Append one JSON line to the event log, rotating it first if it has outgrown ``max_bytes``.

    Through :class:`dol.atomic.LockedAppender` (#341): one ``O_APPEND`` write under the log's
    lock, so concurrent writers never interleave; a line torn by a crash or a full disk is
    completed with its line end before this one, so it cannot swallow it; and the rotation
    rename is taken under the same lock, which the appender follows to the new file.

    ``record`` is flat, whatever is written: ``cloudevents`` (default ``[event_log]
    cloudevents``, off) writes it in that envelope, which every reader here opens
    (:mod:`crowsnest.cloudevent`, #180). ``id`` and ``origin`` are the envelope's names
    when it is read: a record has no such keys of its own.
    """
    from dol.atomic import LockedAppender

    path = _events(events_path)
    if _as_cloudevents() if cloudevents is None else cloudevents:
        from crowsnest.cloudevent import wrap

        record = wrap(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
    with LockedAppender(path, line_end=b"\n") as log:
        with log.lock:
            rotate(path, max_bytes=max_bytes)
        log.append(data)
    return path


def _log(message: str, *, path: str | Path | None = None) -> None:
    """One line about something that went wrong. The last thing that may fail, so it may not."""
    try:
        target = log_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        rotate(target, max_bytes=MAX_LOG_BYTES)
        with target.open("a", encoding="utf-8") as stream:
            stream.write(f"{_now()} {message}\n")
    except Exception:  # noqa: BLE001, S110 -- the logger is the last thing that may fail
        pass


#: The public name of :func:`_log`, for the other modules that swallow an error the same
#: way (the switchboard, the courier): one line in ``hook.log``, never a raise.
log_failure = _log


# --------------------------------------------------------------------------------------
# The event


def _registered(session_id: str, *, home: str | Path | None = None) -> LiveSession | None:
    """The session as the registry has it now, or ``None``: unknown, or unreadable."""
    if session_id:
        try:
            for session in live_sessions(home=home):
                if session.session_id == session_id:
                    return session
        except Exception as exc:  # noqa: BLE001 -- an unreadable registry is not fatal here
            _log(f"registry: {exc!r}")
    return None


def _identify(
    session_id: str, cwd: str, *, home: str | Path | None = None
) -> tuple[str, str]:
    """The session's name and project: the registry's answer, else what the payload allows.

    The registry is the only place the *name* a human gave a session exists, and the hook
    payload does not carry it. Listing it is a directory of small files -- cheaper than
    the transcript read that follows.
    """
    session = _registered(session_id, home=home)
    if session is not None:
        return session.label, session.project
    return session_id[:8], (Path(cwd).name if cwd else "")


def _push_wait(
    record: dict, *, home: str | Path | None, config: str | Path | None
) -> str:
    """Tell the person's phone that this session waits for them (``[wait_push]``, off by
    default): what :func:`crowsnest.waitpush.push_wait` answers, ``""`` when it is off."""
    from crowsnest.waitpush import asks, push_wait

    if not asks(record["notification_type"]):
        return ""
    try:
        from crowsnest.config import guard_settings, wait_push_settings

        settings = wait_push_settings(path=config)
        if not settings.enabled:
            return ""
        from crowsnest import guard

        url = guard.notify_url(settings.notify or guard_settings(path=config).notify)
        session = _registered(record["session_id"], home=home)
        if not url or session is None:
            _log(
                f"wait push: {'the session is not registered' if url else 'no notify URL'}"
            )
            return "failed"
        said = io.StringIO()  # a hook prints nothing: what beaconry says goes to the log
        with contextlib.redirect_stderr(said):
            done = push_wait(
                session,
                record["notification_type"],
                push=lambda title, body, link: guard.notify(
                    url, title, body, click=link, priority="high"
                ),
            )
        if said.getvalue().strip():
            _log(f"wait push: {_one_line(said.getvalue())}")
        if done == "failed":
            _log("wait push: the push failed")
        return done
    except Exception as exc:  # noqa: BLE001 -- the event line already landed
        _log(f"wait push: {exc!r}")
        return "failed"


def _activity(kind: str, payload: dict, session_id: str) -> Activity:
    """The transcript tail, read once per stop and not at all for anything else."""
    if kind != "stop":
        return Activity()
    return read_activity(str(payload.get("transcript_path") or ""), session_id=session_id)


def _detail(kind: str, payload: dict, activity: Activity) -> str:
    """The one line the event carries: why a session wants you, or what it just said."""
    if kind == "notification":
        return _one_line(str(payload.get("message") or ""))
    if kind == "stop":
        said = payload.get("last_assistant_message") or activity.last_assistant_text
        return _one_line(str(said or ""))
    return ""


def _asks_said(kind: str, payload: dict, activity: Activity) -> list[str]:
    """What a stop's final message asks of the person, read as a ledger's free part is
    (:func:`crowsnest.triage.asks_in`); nothing for any other event, or on any failure."""
    if kind != "stop":
        return []
    said = payload.get("last_assistant_message") or activity.last_assistant_text
    try:
        from crowsnest.triage import asks_in

        return asks_in(str(said or ""))
    except Exception as exc:  # noqa: BLE001 -- the stop line already landed
        _log(f"asks: {exc!r}")
        return []


def _ask_marks(payload: dict, activity: Activity) -> dict:
    """What tells a watcher that an ask is one it told already
    (:mod:`crowsnest.repeats`); nothing on any failure, and then the ask is news."""
    said = payload.get("last_assistant_message") or activity.last_assistant_text
    try:
        from crowsnest.repeats import ask_key, is_alone, last_told

        said = str(said or "")
        key = ask_key(said)
        transcript = str(payload.get("transcript_path") or "")
        told = last_told(transcript, before=said) if key else ""
        if not told:
            return {}
        return {"ask_key": key, "ask_alone": is_alone(said), "last_told": told}
    except Exception as exc:  # noqa: BLE001 -- the ask line still lands, unmarked
        _log(f"ask marks: {exc!r}")
        return {}


def _write_ledger(
    name: str,
    record: dict,
    activity: Activity,
    *,
    ledger_dir: str | Path | None = None,
) -> str:
    """The two mechanical fields, and only those. An empty one is left alone, not blanked."""
    fields = {}
    if activity.last_user_prompt:
        fields["last_asked"] = stamped(
            _one_line(activity.last_user_prompt), activity.last_prompt_at
        )
    if record["detail"]:
        fields["last_said"] = stamped(
            record["detail"], activity.last_text_at or record["at"]
        )
    if not fields:
        return ""
    try:
        return update_ledger(name, ledger_dir=ledger_dir, **fields)["path"]
    except Exception as exc:  # noqa: BLE001 -- the event line already landed; keep it
        _log(f"ledger {name!r}: {exc!r}")
        return ""


def _home_label(home: str | Path | None) -> str:
    """The configured name of the home this hook runs in (``main``, ``local``...).

    Matched by path against the config's homes; the directory's own name when none
    matches, so an entry always says *which* account wrote it.
    """
    root = claude_home(home)
    try:
        from crowsnest.config import homes

        for h in homes():
            if Path(h.path).expanduser().resolve() == root.resolve():
                return h.name
    except Exception as exc:  # noqa: BLE001 -- a bad config must not cost the ledger write
        _log(f"home label: {exc!r}")
    return root.name


def _record_session(
    name: str,
    session_id: str,
    *,
    home: str | Path | None,
    at: str,
    ledger_dir: str | Path | None = None,
) -> None:
    """Who wrote this ledger (crowsnest#42): appended once per session, then a no-op."""
    try:
        record_session(
            name, session_id, home=_home_label(home), at=at, ledger_dir=ledger_dir
        )
    except Exception as exc:  # noqa: BLE001 -- the fields already landed; keep them
        _log(f"ledger {name!r} sessions: {exc!r}")


def compacted(payload: dict, *, home: str | Path | None = None, scheduler=None) -> str:
    """What ``crowsnest hook compacted`` prints (a ``SessionStart`` hook on ``compact``,
    #373): the session's standing watches and a reminder that its own timers may be
    gone (:func:`crowsnest.standing.compact_note`). ``""`` when it has no watch, or on any
    failure: Claude Code puts this output in the session's context, so silence is cheap.
    """
    try:
        from crowsnest.standing import compact_note

        payload = payload if isinstance(payload, dict) else {}
        session_id = str(payload.get("session_id") or "")
        if not session_id:
            return ""
        name, _ = _identify(session_id, str(payload.get("cwd") or ""), home=home)
        return compact_note(name, scheduler=scheduler) if name else ""
    except Exception as exc:  # noqa: BLE001 -- a hook may not break a session
        _log(f"compacted: {exc!r}")
        return ""


#: Set to ``1`` in a session crowsnest starts for itself; its hooks then record nothing.
QUIET_ENV_VAR = "CROWSNEST_QUIET_HOOKS"


def handle(
    event: str,
    payload: dict,
    *,
    home: str | Path | None = None,
    ledger_dir: str | Path | None = None,
    events_path: str | Path | None = None,
    config: str | Path | None = None,
) -> dict:
    """Record one hook event: an event line always, a ledger update on ``stop``.

    ``event`` is ``stop`` or ``notification`` (the ``hook_event_name`` spelling works
    too; case does not matter). ``payload`` is the JSON Claude Code wrote on the hook's
    stdin -- see the module docstring for which of its fields are read.

    Returns a JSON-able dict: ``ok``, the ``record`` written, the ``events`` file it went
    to, the ``ledger`` path when one was updated, and ``wait_push``, what came of the push
    a notification asked for (``""``: none, the default, :mod:`crowsnest.waitpush`). **Never raises**: a failure comes
    back as ``ok=False`` with the reason, and is also one line in the hook log.
    """
    if os.environ.get(QUIET_ENV_VAR) == "1":
        # A session crowsnest started for its own use (an action line, say) is not one
        # anyone is watching: its turn ending must not wake the watcher.
        return {"ok": True, "skipped": QUIET_ENV_VAR}
    try:
        kind = str(event or "").strip().lower()
        payload = payload if isinstance(payload, dict) else {}
        session_id = str(payload.get("session_id") or "")
        if not session_id:
            # Every hook payload carries one. Without it an "event" names nobody, and a
            # line in the log saying so is worth more than a line in the stream.
            raise ValueError("hook payload has no session_id")
        cwd = str(payload.get("cwd") or "")
        name, project = _identify(session_id, cwd, home=home)
        activity = _activity(kind, payload, session_id)
        record = {
            "at": _now(),
            "event": kind,
            "session_id": session_id,
            "name": name,
            "project": project,
            "detail": _detail(kind, payload, activity),
        }
        if kind == "notification":
            record["notification_type"] = str(payload.get("notification_type") or "")
        written = append_event(record, events_path=events_path)
        asks = _asks_said(kind, payload, activity)
        if asks:
            # Its own line, so a watcher filtered to loud kinds still hears it (#141).
            append_event(
                {
                    **record,
                    "event": "ask",
                    "detail": _one_line(asks[0]),
                    "asks": len(asks),
                    **_ask_marks(payload, activity),
                },
                events_path=events_path,
            )
        pushed = ""
        if kind == "notification":
            pushed = _push_wait(record, home=home, config=config)
        ledger = ""
        if kind == "stop" and name:
            ledger = _write_ledger(name, record, activity, ledger_dir=ledger_dir)
            if ledger:
                _record_session(
                    name, session_id, home=home, at=record["at"], ledger_dir=ledger_dir
                )
        return {
            "ok": True,
            "record": record,
            "events": str(written),
            "ledger": ledger,
            "asks": len(asks),
            "wait_push": pushed,
        }
    except Exception as exc:  # noqa: BLE001 -- a broken crowsnest may not break a session
        _log(f"{event!r}: {exc!r}")
        return {"ok": False, "event": str(event), "error": repr(exc)}
