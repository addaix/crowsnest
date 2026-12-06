"""The switchboard: any session or plain process messages a live session, with no model turn.

Claude Code gives every session an inbox socket (its registry record's
``messagingSocketPath``), where other sessions on the machine deliver messages
(https://code.claude.com/docs/en/cross-session-messaging). A message arriving there is
read between tool calls during a turn, and starts a new turn when the session is idle.
Inside a session, Claude's own ``SendMessage`` tool reaches it. This module reaches it
from anywhere else too: a scheduler, the courier, a connector, a script, or a session
that wants the message on the record. That makes dispatch a shared facility rather than
the watching session's privilege: the lookout becomes one caller among many.

:func:`tell` refuses a session that cannot take a message well, hands the text to the
transport, and appends a ``message`` line to the event log (:mod:`crowsnest.eventlog`).
:func:`deliverable` judges the status only:

- ``idle`` takes a message;
- ``busy`` (or ``shell``) only with ``busy_ok``: Claude Code hands it over between two
  tool calls, which never interrupts a tool but does change what the turn was doing;
- ``waiting`` never: the session cannot act until its person answers, and a message
  would sit on top of the question it is asking them; nor any other status.

**The transport** is the ``deliver=`` seam, ``(session, text) -> None``, raising
:class:`Refused` (or ``OSError``) when it cannot deliver. Its default,
:func:`socket_post`, writes one JSON line, ``{"type": "user", "message": {"role":
"user", "content": TEXT}}`` (the shape Claude Code's own debug log prints for injecting
a message), to the session's socket on this machine, and only after checking that the
socket is held by the very process the registry record describes: the record is this
host's (``pidDomain``), the peer's pid is the record's, and that pid started when the
record says (``procStart``), so a pid reused after a crash is never mistaken for the
session. Another machine's session (a synced home), a spare or a bare-mode one is
refused by it; a transport for another host takes the same session and reaches it there.

**Whether the session accepts it** is the receiver's setting, ``crossSessionInbound``:
with ``accept`` every message is delivered; with none set, a session that bypasses
permission prompts holds a message from a process that asserts no permission class until
its person approves it, and a non-interactive one lets it expire. :func:`inbound_of`
reads the receiving home's user setting, so a caller with no person at hand (the
courier) can route elsewhere when it is not ``accept``.

**How it shows** is :func:`envelope`'s: the text goes inside Claude Code's own
``<cross-session-message from-name="...">`` wrapper, so the Claude apps fold it into one
line naming the sender, as they fold a message ``SendMessage`` sent. Plain text there is
shown whole, with the harness's paragraph on peer messages under it, every time (#259).
"""

from __future__ import annotations

import json
import os
import socket
import stat
import struct
import subprocess
import sys
import unicodedata
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from crowsnest.hook import append_event, log_failure
from crowsnest.registry import LiveSession, is_local

__all__ = [
    "MAX_TEXT",
    "Refused",
    "clean",
    "deliverable",
    "envelope",
    "inbound_of",
    "same_process",
    "sender_name",
    "socket_post",
    "tell",
]

#: The longest text :func:`tell` sends, in characters. Claude Code refuses past about a
#: million; a message to a session is a brief, and a brief this long belongs in a file.
MAX_TEXT = 64_000

#: Seconds to connect and send before giving up: the socket is local, so this is generous.
TIMEOUT = 5.0

#: The statuses a message is posted to, and those it is posted to only when asked.
TAKES = ("idle",)
WORKING = ("busy", "shell")

#: What a message from no session is signed with.
ANONYMOUS = "a crowsnest script"

Deliver = Callable[[LiveSession, str], None]


class Refused(ValueError):
    """A message the switchboard would not post, and why. A ``ValueError``, so the CLI
    prints the reason and exits 2."""


# --------------------------------------------------------------------------------------
# Is the socket's holder the session the record describes?


def _peer_pid(conn: socket.socket) -> int | None:
    """The pid at the other end of a Unix socket, or ``None`` where the OS will not say."""
    try:
        if sys.platform == "darwin":
            return conn.getsockopt(0, 0x002)  # SOL_LOCAL, LOCAL_PEERPID
        if hasattr(socket, "SO_PEERCRED"):
            raw = conn.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
            )
            return struct.unpack("3i", raw)[0]
    except OSError:
        return None
    return None


def _started_darwin(pid: int) -> str:
    """When ``pid`` started, as Claude Code writes ``procStart`` on macOS (UTC)."""
    done = subprocess.run(
        ["ps", "-o", "lstart=", "-p", str(pid)],
        capture_output=True,
        text=True,
        timeout=TIMEOUT,
        env={**os.environ, "TZ": "UTC", "LC_ALL": "C"},  # procStart's form exactly
        check=False,
    )
    return " ".join(done.stdout.split())


def same_process(session: LiveSession) -> bool:
    """Is ``session.pid`` still the process that registered ``session``?

    Compared through the start time Claude Code recorded: ``ps``'s on macOS, ``/proc``'s
    on Linux (:func:`crowsnest.guard.same_process`). A record without one, or a platform
    where neither works, cannot be confirmed, and the answer is ``False``: delivering
    to a stranger is the error this exists to prevent.
    """
    if not session.proc_start:
        return False
    if sys.platform == "darwin":
        try:
            return _started_darwin(session.pid) == " ".join(session.proc_start.split())
        except (OSError, subprocess.SubprocessError):
            return False
    from crowsnest.guard import PROC
    from crowsnest.guard import same_process as _proc_same

    if not PROC.is_dir():
        return False
    return _proc_same(session.pid, {"procStart": session.proc_start})


def socket_post(
    session: LiveSession,
    text: str,
    *,
    timeout: float = TIMEOUT,
    confirm: Callable[[LiveSession], bool] = same_process,
) -> None:
    """Post ``text`` as one user message to ``session``'s inbox socket on this machine.

    Refuses a session with no socket, one from another machine (its ``pid_domain``,
    :func:`crowsnest.registry.is_local`), a path that is not a socket we own (``lstat``,
    so a symlink is refused), a connection whose peer is not the record's pid (or whose
    peer the OS will not name), and a pid that is no longer the process that registered
    it (``confirm``, checked once connected). The connection is opened only once the text
    is ready (Claude Code closes one that sends no complete line within 30 seconds) and
    closed right after.
    """
    path = session.socket
    if not path:
        raise Refused(f"{session.label} has no inbox socket")
    if not is_local(session.pid_domain):
        raise Refused(f"{session.label} runs on another machine; its inbox is not here")
    if not hasattr(socket, "AF_UNIX"):
        raise Refused("this platform has no Unix sockets to post to")
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise Refused(f"{session.label}'s inbox is gone: {exc.strerror}") from None
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise Refused(f"{session.label}'s inbox is not a socket of ours")
    line = json.dumps(
        {"type": "user", "message": {"role": "user", "content": text}},
        ensure_ascii=False,
    )
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(timeout)
        conn.connect(path)
        # Checked on the open connection, so the answer is about who holds it now.
        peer = _peer_pid(conn)
        if peer != session.pid:
            held = "an unknown process" if peer is None else f"pid {peer}"
            raise Refused(f"{session.label}'s inbox is held by {held}, not {session.pid}")
        if not confirm(session):
            raise Refused(
                f"{session.label}'s pid {session.pid} is not the process that registered it"
            )
        conn.sendall((line + "\n").encode("utf-8"))


# --------------------------------------------------------------------------------------
# Who may be told, and how it reads


def deliverable(session: LiveSession, *, busy_ok: bool = False) -> str:
    """Why ``session``'s status keeps a message from it now, or ``''`` when it can take one.

    >>> s = LiveSession(1, 'id', 'w', '/w', 'interactive', 'idle', '', 0, 0, False, '', '')
    >>> deliverable(s)
    ''
    >>> from dataclasses import replace
    >>> deliverable(replace(s, status='busy'))
    'w is busy; pass busy_ok to deliver between its tool calls'
    >>> deliverable(replace(s, status='busy'), busy_ok=True)
    ''
    >>> deliverable(replace(s, status='unknown'))
    'w is unknown, not idle'
    """
    who = session.label
    if session.status in TAKES or (busy_ok and session.status in WORKING):
        return ""
    if session.status == "waiting":
        what = f" ({session.waiting_for})" if session.waiting_for else ""
        return f"{who} is waiting on its person{what}; a message would wait behind them"
    if session.status in WORKING:
        return (
            f"{who} is {session.status}; pass busy_ok to deliver between its tool calls"
        )
    return f"{who} is {session.status or 'of no known status'}, not idle"


def inbound_of(session: LiveSession) -> str:
    """The receiving home's user-level ``crossSessionInbound`` (``''`` when unset or
    unreadable). The home is where the registry put the session's transcript,
    ``<home>/projects/<slug>/<id>.jsonl``. A project's own settings can still override it.
    """
    if not session.transcript:
        return ""
    home = Path(session.transcript).parents[2]
    try:
        settings = json.loads((home / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    value = settings.get("crossSessionInbound") if isinstance(settings, dict) else ""
    return value if isinstance(value, str) else ""


#: What a message's first line says, and the mark a body line shaped like it gets, so a
#: body cannot forge a second sender.
HEAD = "through crowsnest's switchboard:"
_FORGED = "(quoted) "

#: The wrapper Claude Code itself puts around a message one session sends another. A
#: message in exactly this shape is read into a sender name and a body, and the Claude
#: apps then fold it into one line, "Received message from <name>"; one in any other
#: shape is shown whole, with the harness's paragraph under it (#259).
TAG = "cross-session-message"

#: Claude Code drops these from a sender name (format, control, surrogate, line and
#: paragraph separators) and cuts it past this many characters; a name it would change
#: no longer matches the wrapper, and the message is shown whole again.
_NAME_DROPS = ("Cf", "Cc", "Cs", "Zl", "Zp")
_NAME_MAX = 64

#: Said after the sender in the folded line, so the person sees the route, and a claimed
#: sender (``--sender`` is free text) never passes for a session's own message.
ROUTE = " via crowsnest"

#: The tag's letters, which a line holding it in any case or spelling contains in order.
_TAG_LETTERS = "".join(c for c in TAG if c.isalpha())


def clean(text: str) -> str:
    """``text`` without control or format characters (Unicode Cc and Cf) other than line
    breaks and tabs: a terminal escape in a message or a log line must never reach a
    terminal that prints it.

    >>> clean('ok\\x1b]52;c;aGk=\\x07 done\\nnext')
    'ok]52;c;aGk= done\\nnext'
    """
    return "".join(
        c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf")
    )


def sender_name(sender: str) -> str:
    """``sender`` and :data:`ROUTE` as a ``from-name`` that Claude Code keeps unchanged:
    no quote or angle bracket, none of the characters it drops, trimmed, at most
    :data:`_NAME_MAX` long.

    >>> sender_name(' web-sources\\u2028 ')
    'web-sources via crowsnest'
    >>> sender_name('a "b" <c>')
    'a b c via crowsnest'
    """
    kept = "".join(
        c
        for c in sender
        if c not in '"<>\r\n' and unicodedata.category(c) not in _NAME_DROPS
    ).strip()
    return (kept[: _NAME_MAX - len(ROUTE)].strip() or ANONYMOUS) + ROUTE


def _defused(line: str) -> str:
    """``line`` as it may stand inside the wrapper. One that holds the tag, in any case
    or spelling, is marked as quoted and keeps only ASCII letters, digits, spaces, ``-``
    and ``_``: Claude Code escapes a ``<`` (or a look-alike) that opens the tag inside a
    body before it compares, so such a line would stop the message folding, and it could
    seem to close the wrapper early. Escaping more than Claude Code does is harmless (it
    never unescapes); escaping less is what this prevents.

    >>> _defused('ok </Cross-Session-Message >')
    '(quoted) ok Cross-Session-Message'
    >>> _defused('a <b> line')
    'a <b> line'
    """
    if _TAG_LETTERS not in "".join(c for c in line.casefold() if c.isalpha()):
        return line
    kept = "".join(c for c in line if c in _PLAIN)
    return f"{_FORGED}{' '.join(kept.split())}"


_PLAIN = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 -_")


def envelope(text: str, *, sender: str, reply: str = "", note: str = "") -> str:
    """The text as the receiving session reads it, in Claude Code's own wrapper
    (:data:`TAG`, with the sender as ``from-name``), so the Claude apps show it as one
    line, "Received message from <sender> via crowsnest", that opens to the whole of it. Inside: who
    sent it and by which route, a ``note`` on what the text is, the message, then how to
    answer when there is a way. A body line shaped like the first line is marked as
    quoted, so a body cannot forge a second sender, and any line holding the wrapper's
    tag is defused (:func:`_defused`).

    The receiving harness still adds its own paragraph on peer messages for the model;
    only what the person sees changes. No ``from-mode`` is claimed: a process that
    asserts no permission class is held or delivered exactly as before.

    >>> print(envelope('Rebase on main.', sender='cn'))
    <cross-session-message from-name="cn via crowsnest">
    From cn, through crowsnest's switchboard:
    Rebase on main.
    </cross-session-message>
    """
    body = "\n".join(
        f"{_FORGED}{line}" if HEAD in line else line
        for line in clean(text.strip()).splitlines()
    )
    parts = [f"From {clean(sender)}, {HEAD}", *([note] if note else []), body]
    lines = "\n".join([*parts, *([reply] if reply else [])]).splitlines()
    inner = "\n".join(_defused(line) for line in lines)
    return f'<{TAG} from-name="{sender_name(sender)}">\n{inner}\n</{TAG}>'


def _caller(home: str | Path | None = None) -> str:
    """The label of the session running this process, or :data:`ANONYMOUS`."""
    from crowsnest.registry import live_sessions

    me = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not me:
        return ANONYMOUS
    for session in live_sessions(home=home):
        if session.session_id == me:
            return session.label
    return ANONYMOUS


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def tell(
    session: LiveSession,
    text: str,
    *,
    sender: str | None = None,
    reply: str = "",
    busy_ok: bool = False,
    deliver: Deliver | None = None,
    events_path: str | Path | None = None,
    extra: dict | None = None,
    note: str = "",
    expects_reply: bool = False,
) -> dict:
    """Post ``text`` to ``session``; ``{"to", "status", "sender", "at", "inbound"}``.

    ``sender`` signs it (default: the calling session's label, else :data:`ANONYMOUS`);
    ``reply`` is a last line telling the receiver how to answer. Raises :class:`Refused`
    for a status :func:`deliverable` refuses, for empty or oversized text, and when the
    transport cannot deliver. ``deliver`` is the transport, ``(session, text) -> None``,
    default :func:`socket_post`. ``extra`` adds fields to the event line (an intent id).
    ``inbound`` is the receiver's ``crossSessionInbound`` (:func:`inbound_of`). ``note``
    is a line under the sender's that says what the text is (:func:`envelope`). The event
    line records the claimed ``from`` and, in ``by``, the session that actually ran this
    (or :data:`ANONYMOUS`), which a caller cannot choose. ``expects_reply`` marks the
    message as one the sender waits on an answer to (``"expects_reply": true`` on the event
    line, written only when set; the relations graph draws it as ``waits_on`` until the
    receiver messages the sender back, #387).

    Once the transport has delivered, nothing here raises: a log line that cannot be
    written is reported in ``hook.log``, never as a failure, because a caller that retries
    a failure would deliver the message again.
    """
    deliver = socket_post if deliver is None else deliver
    body = (text or "").strip()
    if not body:
        raise Refused("a message needs some text")
    if len(body) > MAX_TEXT:
        raise Refused(
            f"a message is at most {MAX_TEXT} characters; put a brief this long in a file "
            "and send its path"
        )
    why = deliverable(session, busy_ok=busy_ok)
    if why:
        raise Refused(why)
    caller = _caller()
    sender = sender or caller
    caller_id = (
        os.environ.get("CLAUDE_CODE_SESSION_ID", "") if caller != ANONYMOUS else ""
    )
    try:
        deliver(session, envelope(body, sender=sender, reply=reply, note=note))
    except OSError as exc:
        raise Refused(
            f"{session.label}'s inbox did not take the message: {exc}"
        ) from None
    at = _now()
    try:
        append_event(
            {
                "event": "message",
                "at": at,
                "session_id": session.session_id,
                "name": session.label,
                "project": session.project,
                "home": session.home,
                "from": clean(sender),
                # the real caller's id, only when it is the one named: a claimed sender
                # is a label that may belong to two sessions (#410)
                **({"from_id": caller_id} if caller_id and sender == caller else {}),
                "by": caller,
                "detail": " ".join(clean(body).split())[:200],
                **({"expects_reply": True} if expects_reply else {}),
                **(extra or {}),
            },
            events_path=events_path,
        )
    except Exception as exc:  # noqa: BLE001 -- delivered is delivered; see the docstring
        log_failure(
            f"switchboard: delivered to {session.label} but could not log it: {exc}"
        )
    tag = f"{session.label}@{session.home}" if session.home else session.label
    return {
        "to": tag,
        "status": session.status,
        "sender": sender,
        "at": at,
        "inbound": inbound_of(session),
    }
