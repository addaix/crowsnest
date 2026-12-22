"""One push when a session starts waiting for its person (#650).

A session that asks for a permission in a plain terminal, or in the background, waits
unseen. Claude Code says so through its ``Notification`` hook, about six seconds after
nobody answered, and ``crowsnest hook notification`` already runs there. With
``[wait_push] enabled = true`` (off by default) that hook also pushes, to ``[wait_push]
notify`` or else ``[guard] notify``: which session, what kind of answer it waits for, and
a link to it when it runs with Remote Control. Never the request itself, nor a title Claude
Code made from the conversation (:attr:`crowsnest.registry.LiveSession.public_label`): a
push goes through a relay.

**One push per wait.** A wait is the session's id and the time its registry record began
to say ``waiting``, so a second notification about the same prompt is quiet and the next
prompt is not. A session whose record does not say ``waiting`` has no such time; it is
pushed at most once per :data:`UNDATED_S`. The mark is an empty file dated by its push and
made before it, which only one of two hooks at once can make (of an undated wait, whose old
mark both may clear away, very rarely both). A push that fails takes it back and is not
retried: the hook's log says so, and a further notification of the same wait pushes.

Where the ``beacon`` extra is installed, each push is a notice of beaconry's source
:data:`SOURCE`: ``beaconry list crowsnest-waits`` shows them, and ``beaconry silence crowsnest-waits
<session> --for 4h --reason ... --by ...`` quiets one session (``'*'``: all). Without it,
or when beaconry fails, the push goes out all the same.

Answering from the push is not here: it needs an endpoint the phone can reach (#283).

>>> asks('permission_prompt'), asks('idle_prompt')
('a permission', '')
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from crowsnest.paths import data_dir
from crowsnest.registry import LiveSession

__all__ = ["SOURCE", "UNDATED_S", "WAITS", "asks", "check_key", "push_wait"]

#: The notification types that say a session waits for its person, and for what.
#: ``idle_prompt`` is not one: a finished turn is not a question.
WAITS = {
    "permission_prompt": "a permission",
    "elicitation_dialog": "an answer",
    "elicitation_url_dialog": "an answer",
    "agent_needs_input": "an answer",
}

#: beaconry's source name for these notices.
SOURCE = "crowsnest-waits"

#: How long a push covers a session whose registry record does not date its wait.
UNDATED_S = 1800.0

#: How long a mark is kept: a session that is gone leaves none for ever.
KEEP_S = 7 * 86400.0


def asks(notification_type: str) -> str:
    """What a session waits for, by its notification's type; ``""`` when it does not wait."""
    return WAITS.get(notification_type, "")


def check_key(label: str) -> str:
    """The session's name as beaconry silences it: one word.

    >>> check_key('my session'), check_key('fixer')
    ('my-session', 'fixer')
    """
    return re.sub(r"\s+", "-", label.strip()) or "session"


def _mark(folder: Path, session_id: str, since: float, now: float) -> Path | None:
    """The file that says this wait was pushed, made now; ``None`` when an earlier mark
    covers it: one dated after the wait began (``since``; 0: unknown, so the last
    :data:`UNDATED_S`). Marks of the session's earlier waits, and week-old ones, go."""
    ours = re.sub(r"[^A-Za-z0-9-]", "_", session_id)
    folder.mkdir(parents=True, exist_ok=True)
    for old in list(folder.iterdir()):
        try:
            made = old.stat().st_mtime
        except OSError:
            continue  # another hook's push failed and took it back
        mine = old.name.split(".")[0] == ours
        if mine and made >= (since or now - UNDATED_S):
            return None
        if mine or made < now - KEEP_S:
            old.unlink(missing_ok=True)
    mark = folder / f"{ours}.{int(since * 1000)}"
    try:
        os.close(os.open(mark, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        return None
    os.utime(mark, (now, now))
    return mark


def _noticed(key: str, title: str, body: str, push: Callable[[], bool]) -> str:
    """Push as a beaconry notice: ``pushed``, ``failed``, or ``silenced`` by its person.
    Without beaconry, or when it fails before the push, a plain push."""
    sent: list[bool] = []

    def send(notice: Any = None) -> tuple[bool, str]:
        del notice  # beaconry records it; the words pushed are ours
        sent.append(False)
        sent[-1] = push()
        return sent[-1], "" if sent[-1] else "the push failed"

    send.channel = "crowsnest"  # type: ignore[attr-defined]
    try:
        import beaconry
        from beaconry.settings import silenced_by

        if silenced_by(key, beaconry.silences(SOURCE), time.time()):
            return "silenced"
        check = {"key": key, "label": key, "status": "warn", "value": body}
        beaconry.notify(
            {
                "source": SOURCE,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "title": title,
                "body": body,
                "checks": [check],
            },
            send=send,
        )
    except Exception:  # noqa: BLE001 -- the person is told, whatever the record does
        if not sent:
            send()
    return "pushed" if sent and sent[-1] else "failed"


def push_wait(
    session: LiveSession,
    notification_type: str,
    *,
    push: Callable[[str, str, str], bool],
    folder: str | Path | None = None,
    now: float | None = None,
) -> str:
    """Push once that ``session`` waits for its person; say what came of it: ``pushed``,
    ``failed`` (a further notification would try again), ``told`` (this wait was already
    pushed), ``silenced``, or ``""`` for a type that is no wait.

    ``push(title, body, link)`` sends; ``folder`` keeps the marks (default
    ``data_dir()/waits``).
    """
    what = asks(notification_type)
    if not what:
        return ""
    now = time.time() if now is None else now
    since = session.status_since if session.status == "waiting" else 0.0
    mark = _mark(
        Path(folder) if folder else data_dir() / "waits", session.session_id, since, now
    )
    if mark is None:
        return "told"
    label = session.public_label
    title, body = f"{label} waits for you", f"It needs {what}."

    def send() -> bool:
        return bool(push(title, body, session.session_url))

    done = "failed"
    try:
        done = _noticed(check_key(label), title, body, send)
    finally:
        if done == "failed":
            mark.unlink(missing_ok=True)
    return done
