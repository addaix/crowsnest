"""Keep a session running: the lookout's supervisor, one cheap tick at a time (#561).

A scheduler runs ``crowsnest keep NAME`` every minute or few. A tick costs a registry
read when all is well: no model, no transcript. It answers one question, *is a live
session of that name running here?*, from the registry and the pid being a running
``claude`` (:func:`crowsnest.guard.claude_alive`), never from a tmux pane: a pane where
``claude`` has exited to its shell is not a running lookout.

When it is not running, :func:`tick` restarts it through ``restart`` (by default
:func:`crowsnest.tools.revive`: the last session of that name resumed, which keeps its
Remote Control link, else a fresh one), and paces itself:

- **backoff**: after the n-th try the next waits ``first_wait * 2**(n-1)``, at most
  ``max_wait``. The wait runs from every try, whether it seemed to work or not, so a
  session that comes up and dies at once is not restarted every minute;
- **one push** after ``alert_after`` tries, one when it gives up, and one when the
  session is back after either;
- **a stop**: after ``give_up_after`` tries it tries nothing more (``gave_up``) until
  :func:`reset` or until the session is seen running again;
- **an outage ends** only when the session has run for ``stable_after`` since the last
  try: until then a session that dies again counts against the same outage.

Before a try, ``login`` is asked (:func:`crowsnest.login.login_status`, #718). When Claude
Code says the account is not logged in, nothing is started and nothing is counted: one
push says so, and the next tick asks again, so the session comes back by itself once the
person has logged in. No answer is no reason to wait: the try goes on.

A machine runs one session of a name (spawn refuses a second). When the one of that name
runs in another account than the one kept (``elsewhere``, #788), nothing is started and
nothing is counted: the tick says which account, one push does too, and the session is
started once that one has ended.

A leftover tmux session with the same name blocks a restart (spawn refuses a name whose
tmux session exists). ``set_aside`` deals with it: by default
:func:`set_aside_pane` renames it ``NAME-stale-<time>`` (never kills it), and only when
it is older than ``DFLT_STALE_PANE_S`` and no ``claude`` process runs inside it, since
resuming beside a live one would put two processes on one conversation.

Its state is one JSON document per name (``data_dir()/keep/NAME.json``, :func:`dflt_store`):
``state`` is ``up``, ``restarting``, ``gave_up`` or ``off``, with ``down_since``,
``tries``, ``next_try``, ``last_try``, ``last_error``, ``no_login`` (why nothing is
started), ``elsewhere`` (the name was seen in another account: ``why``, ``at``, and per
``why`` when that was ``said`` in the log and last so once ``told`` in a push)
and ``warning``. The page reads it (:func:`down`)
and says plainly when a kept session is not running. **The document is stored data**:
add a field only as optional.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable, MutableMapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

__all__ = [
    "DFLT_ALERT_AFTER",
    "DFLT_FIRST_WAIT_S",
    "DFLT_GIVE_UP_AFTER",
    "DFLT_MAX_WAIT_S",
    "DFLT_STABLE_AFTER_S",
    "DFLT_STALE_PANE_S",
    "SAY_EVERY_S",
    "STATES",
    "cannot",
    "dflt_store",
    "down",
    "keep_dir",
    "reset",
    "runs_elsewhere",
    "set_aside_pane",
    "switch",
    "tick",
    "wait_after",
]

#: The wait after the first failed try, and the longest wait between two tries.
DFLT_FIRST_WAIT_S = 60.0
DFLT_MAX_WAIT_S = 30 * 60.0

#: The try after which the owner gets one push, and the one after which it stops.
DFLT_ALERT_AFTER = 3
DFLT_GIVE_UP_AFTER = 8

#: How long a restarted session must run before its outage is over.
DFLT_STABLE_AFTER_S = 10 * 60.0

#: How old a leftover tmux session must be before it is set aside: a slow start may
#: still be registering in a younger one.
DFLT_STALE_PANE_S = 5 * 60.0

#: How long after a tick that worked a mistake in the settings is worth a push.
CANNOT_AFTER_S = 60 * 60.0

#: How often the same news is worth another line in a scheduler's log.
SAY_EVERY_S = 60 * 60.0

#: How long the name must not have been seen in another account before that is pushed again.
TELL_AGAIN_S = 24 * 60 * 60.0

#: What a tick does that is no news: all is well, or it is as the last line said.
QUIET = ("alive", "off", "waiting")

STATES = ("up", "restarting", "gave_up", "off")

#: What becomes of a message for a session that is down, in the keeper's words.
HELD_WORDS = "Messages to it are held for the courier's hold, then marked not delivered."

#: A name a document is kept under: a session name as people give them.
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")

VERSION = 1

#: The push about a name that runs in another account.
ELSEWHERE_TITLE = "{} runs in another account"

#: What a document notes of a push that did not go out: which, how often, when to try again.
UNSENT = ("unsent_title", "unsent", "next_push")
#: What says that the person was last told it is down: the marks of this outage's alarms,
#: and that of an earlier one whose answer they never got (since when it was down then,
#: or true where that is not known).
ALARMS = ("alerted", "told_login", "owed")
#: What a document holds about one outage, forgotten when it is over.
OUTAGE = (
    "down_since",
    "tries",
    "next_try",
    "last_error",
    "no_login",
    "told_gave_up",
    *ALARMS,
    *UNSENT,
)


def keep_dir(root: str | Path | None = None) -> Path:
    """Where the documents live: ``root``, else ``data_dir()/keep``."""
    if root is not None:
        return Path(root)
    from crowsnest.paths import data_dir

    return data_dir() / "keep"


def dflt_store(root: str | Path | None = None) -> MutableMapping[str, dict]:
    """One JSON file per kept name under :func:`keep_dir`."""
    from crowsnest.recent import JsonFiles

    return JsonFiles(keep_dir(root), key=NAME)


def wait_after(
    tries: int, *, first: float = DFLT_FIRST_WAIT_S, most: float = DFLT_MAX_WAIT_S
) -> float:
    """Seconds to wait after the ``tries``-th try.

    >>> [wait_after(n, first=60, most=600) for n in (1, 2, 3, 4, 5, 9)]
    [60, 120, 240, 480, 600, 600]
    """
    return min(first * 2 ** max(0, tries - 1), most)


def _iso(moment: datetime) -> str:
    return (
        moment.astimezone(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def _at(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else None


def _hhmm(value: Any) -> str:
    moment = _at(value)
    return f"{moment.astimezone(timezone.utc):%H:%M} UTC" if moment else "?"


def tick(
    name: str,
    *,
    live: Callable[[str], Any],
    restart: Callable[[str], dict],
    notify: Callable[[str, str], Any] = lambda title, body: False,
    set_aside: Callable[[str], str] = lambda name: "",
    elsewhere: Callable[[str], str] | None = None,
    login: Callable[[], dict] | None = None,
    store: MutableMapping[str, dict] | None = None,
    now: datetime | None = None,
    first_wait: float = DFLT_FIRST_WAIT_S,
    max_wait: float = DFLT_MAX_WAIT_S,
    alert_after: int = DFLT_ALERT_AFTER,
    give_up_after: int = DFLT_GIVE_UP_AFTER,
    stable_after: float = DFLT_STABLE_AFTER_S,
) -> dict:
    """One look at ``name``; the document it leaves, with ``action`` saying what it did.

    ``live(name)`` is the running session (an object with ``pid`` and
    ``session_url``), or ``None``. ``restart(name)`` brings it back and returns
    :func:`crowsnest.tools.revive`'s answer (``action`` ``resumed``, ``fresh`` or
    ``alive`` with a ``pid`` is a start; anything else, or raising, a failure).
    ``set_aside(name)`` clears a leftover pane: ``''`` when there was none, the new name
    when one was moved, or raises ``ValueError`` saying why it must not be (a ``claude``
    still runs in it), which counts as a failed try. ``notify(title, body)`` pushes.
    ``elsewhere(name)`` says that the name runs in another account of this machine
    (:func:`runs_elsewhere`; ``""``: it does not), asked only when ``live`` finds none.
    ``login()`` is :func:`crowsnest.login.login_status`'s answer, asked only before a try
    (``None``: never).

    ``action`` is ``alive``, ``off``, ``waiting`` (backing off), ``elsewhere``, ``no_login``,
    ``gave_up``, ``restarted`` or ``failed``. ``news`` is whether it is worth a line in a
    log: not when all is well, and the same thing again only every :data:`SAY_EVERY_S`.
    """
    store = dflt_store() if store is None else store
    if not NAME.match(name or ""):
        raise ValueError(f"{name!r} is not a session name")
    now = now or datetime.now(timezone.utc)
    stamp = _iso(now)
    try:
        doc = dict(store[name])
    except KeyError:
        doc = {}
    doc.update(v=VERSION, name=name, checked_at=stamp)
    doc.pop("cannot", None)  # its settings can be read again

    def done(action: str) -> dict:
        said = doc.get("said") if isinstance(doc.get("said"), dict) else {}
        before = _at(said.get("at"))
        news = action not in QUIET and (
            said.get("action") != action
            or before is None
            or before > now  # the clock was set back: never silent until it catches up
            or (now - before).total_seconds() >= SAY_EVERY_S
        )
        if news:
            doc["said"] = {"action": action, "at": stamp}
        elif action == "alive":
            doc.pop("said", None)  # what happens after this is news again
        store[name] = doc
        return {**doc, "action": action, "news": news}

    def wait(tries: int) -> str:
        return _iso(
            now + timedelta(seconds=wait_after(tries, first=first_wait, most=max_wait))
        )

    def push(title: str, body: str, *, waits_as: str = "") -> bool:
        """Whether the person is told now. One that failed is tried again, less and less
        often: it may have reached them all the same. ``waits_as``: the title of another
        one that failed, whose times it keeps to."""
        key = waits_as or title
        due = _at(doc.get("next_push")) if doc.get("unsent_title") == key else None
        if due is not None and now < due <= now + timedelta(seconds=max_wait):
            return False
        if notify(title, body) is not False:
            for key in UNSENT:
                doc.pop(key, None)
            return True
        again = doc.get("unsent_title") == key
        doc["unsent"] = int(doc.get("unsent") or 0) * again + 1
        doc["unsent_title"] = key
        doc["next_push"] = wait(doc["unsent"])
        return False

    def away(why: str) -> dict:
        """The name runs in another account. Two keepers of one name share this document:
        an outage is forgotten only as ``alive`` forgets one, else each would wipe the
        other's backoff, and what was said is kept per account with times of its own,
        since the other's ``alive`` each minute must not make this news, or a push, each
        minute. What the person was told last is what is so: an alarm said before is
        answered by this push, and one after it is said again."""
        last = _at(doc.get("last_try"))
        over = last is None or (now - last).total_seconds() >= stable_after
        alarm = any(doc.get(key) for key in ALARMS)
        if over:
            for key in OUTAGE:
                if key not in (*UNSENT, *ALARMS):
                    doc.pop(key, None)
        doc["state"] = "up"
        was = doc.get("elsewhere") if isinstance(doc.get("elsewhere"), dict) else {}

        def lately(key: str, seconds: float) -> dict[str, str]:
            times = was.get(key) if isinstance(was.get(key), dict) else {}
            return {
                w: at
                for w, at in times.items()
                if _at(at) and 0 <= (now - _at(at)).total_seconds() < seconds
            }

        told, said = lately("told", TELL_AGAIN_S), lately("said", SAY_EVERY_S)
        news = why not in said
        if (why in told and not (alarm and over)) or push(
            ELSEWHERE_TITLE.format(name),
            f"{why} It is started here once that one has ended.",
        ):
            if why not in told or over:
                for key in ALARMS:
                    doc.pop(key, None)
            told[why] = stamp  # when it was last so, once told
        said.setdefault(why, stamp)
        doc["elsewhere"] = {"why": why, "at": stamp, "said": said, "told": told}
        store[name] = doc
        return {**doc, "action": "elsewhere", "news": news}

    if doc.get("state") == "off":
        return done("off")

    session = live(name)
    if session is not None:
        doc.update(
            state="up",
            pid=getattr(session, "pid", 0),
            session_url=getattr(session, "session_url", "") or "",
        )
        last = _at(doc.get("last_try"))
        # an alarm may outlast its outage: that one is over, and the push to say so
        # failed, here or in :func:`away`
        alarm = any(doc.get(key) for key in ALARMS)
        if (doc.get("down_since") or alarm) and (
            last is None or (now - last).total_seconds() >= stable_after
        ):
            # the other account's keeper may still have to say its own (:func:`away`)
            theirs = doc.get("unsent_title") == ELSEWHERE_TITLE.format(name)
            answered, ended = True, bool(doc.get("down_since"))
            if alarm:
                since = doc.get("owed") or doc.get("down_since")
                answered = push(
                    f"{name} is running again",
                    f"{name} is back (pid {doc['pid']})"
                    + (
                        f" after {doc['tries']} restart(s)"
                        if doc.get("tries") and not doc.get("owed")
                        else ""
                    )
                    + (f"; it was down from {_hhmm(since)}." if _at(since) else "."),
                    waits_as=ELSEWHERE_TITLE.format(name) if theirs else "",
                )
            for key in OUTAGE:
                if key in UNSENT and (theirs or not answered):
                    continue
                if key in ALARMS and not answered:
                    continue  # the last they heard is that it is down: said again
                doc.pop(key, None)
            if ended:
                doc["up_since"] = stamp
            if not answered and since:
                doc["owed"] = since
        doc.setdefault("up_since", stamp)
        return done("alive")

    if why := (elsewhere(name) if elsewhere else ""):
        return away(why)
    doc.pop("pid", None)
    doc.pop("up_since", None)
    if not doc.get("down_since"):
        doc.update(down_since=stamp, tries=0)
        # an alarm of the outage before, kept while its answer could not be pushed, does
        # not speak for this one, and its answer is still owed when this one is over
        if any([doc.pop("alerted", None), doc.pop("told_login", None)]):
            doc.setdefault("owed", True)  # since when is not known

    def give_up(error: str) -> dict:
        doc["state"] = "gave_up"
        doc.pop("next_try", None)
        told = push(
            f"{name} is down: stopped trying",
            f"{name} has not stayed up here since {_hhmm(doc['down_since'])}; "
            f"{doc.get('tries', 0)} restarts (last: {_for_push(error)}). {HELD_WORDS} "
            f"To try again: crowsnest keep {name} --reset",
        )
        doc["alerted"] = True
        doc["told_gave_up"] = told  # a push that failed is tried again
        if told:
            doc.pop("owed", None)
        return done("gave_up")

    if doc.get("state") == "gave_up":
        if doc.get("told_gave_up") is False:
            return give_up(str(doc.get("last_error") or "it did not stay up"))
        return done("gave_up")
    if int(doc.get("tries") or 0) >= give_up_after:
        # Every try of this outage counts, the ones that seemed to work too: a session
        # that comes up and dies each time is not restarted forever.
        return give_up(str(doc.get("last_error") or "it did not stay up"))
    nxt = _at(doc.get("next_try"))
    # further off than any wait: the clock was set back since
    if nxt is not None and now < nxt <= now + timedelta(seconds=max_wait):
        doc["state"] = "restarting"
        return done("waiting")

    account = login() if login else {}
    if account.get("ok") is False:
        doc.update(state="restarting", no_login=_one_line(account.get("why") or ""))
        if not doc.get("told_login"):
            told = push(
                f"{name} is down: not logged in",
                f"{name} is not running here since {_hhmm(doc['down_since'])}, and is not "
                f"restarted: {doc['no_login']}. It comes back by itself after that. "
                f"{HELD_WORDS}",
            )
            doc["told_login"] = told  # a push that failed is tried again
            if told:
                doc.pop("owed", None)
        return done("no_login")
    doc.pop("no_login", None)
    doc["warning"] = _one_line(account.get("why") or "")
    if not doc["warning"]:
        del doc["warning"]

    tries = int(doc.get("tries") or 0) + 1
    try:
        moved = set_aside(name)
        if moved:
            doc["set_aside"] = moved
        result = restart(name)
    except Exception as exc:  # noqa: BLE001 -- a try that fails is counted, never raised
        result, error = {}, _one_line(str(exc) or repr(exc))
    else:
        if isinstance(result, dict) and result.get("action") == "alive":
            # It was running all along (under another name, or registered since the
            # look above): nothing was started, so it is no try and no outage.
            for key in OUTAGE:
                if key not in ALARMS:
                    doc.pop(key, None)
            doc.update(
                state="up",
                pid=result.get("pid", 0),
                session_url=result.get("session_url", "") or "",
                up_since=stamp,
            )
            return done("alive")
        if isinstance(result, dict) and result.get("action") == "elsewhere":
            return away(str(result.get("how") or ""))  # registered since the look above
        error = (
            ""
            if _started(result)
            else _one_line(result.get("how") or result.get("action") or "did not start")
        )
    doc.update(tries=tries, last_try=stamp)

    if not error:
        doc.update(
            state="up",
            pid=result.get("pid", 0),
            session_url=result.get("session_url", "") or "",
            restarted=result.get("action", ""),
            next_try=wait(tries),
        )
        doc.pop("last_error", None)
        action = "restarted"
    else:
        doc["last_error"] = error
        action = "failed"
        if tries >= give_up_after:
            return {**give_up(error), "action": action}
        doc["state"] = "restarting"
        doc["next_try"] = wait(tries)
    if tries >= alert_after and not doc.get("alerted"):
        last = f" (last: {_for_push(error)})" if error else ""
        told = push(
            f"{name} is down",
            f"{name} has not stayed up since {_hhmm(doc['down_since'])}; {tries} "
            f"restarts so far{last}. Next try {_hhmm(doc.get('next_try'))}. {HELD_WORDS}",
        )
        doc["alerted"] = told
        if told:
            doc.pop("owed", None)
    return done(action)


def runs_elsewhere(name: str, account: str) -> str:
    """What is said when ``name`` is running, but in another account than the one asked for.

    >>> print(runs_elsewhere("lookout", "work"))
    lookout is running in the account 'work', and a machine runs one session of a name: nothing was started.
    """
    return (
        f"{name} is running in the account {account!r}, and a machine runs one session of "
        "a name: nothing was started."
    )


def _started(result: Any) -> bool:
    return (
        isinstance(result, dict)
        and result.get("action") in ("alive", "resumed", "fresh")
        and bool(result.get("pid"))
    )


def _one_line(text: str, limit: int = 200) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _for_push(error: str) -> str:
    """``error`` for a push: what a session's terminal shows stays on this machine (#768).

    >>> _for_push("the session is showing pane shows: > Rotate the bank key | ok")
    'the session is showing lines kept on this machine'
    """
    from crowsnest.spawn import PANE_SHOWS

    said, quoted, _ = error.partition(PANE_SHOWS)
    return f"{said}lines kept on this machine" if quoted else error


def switch(
    name: str,
    *,
    on: bool,
    store: MutableMapping[str, dict] | None = None,
    now: datetime | None = None,
) -> dict:
    """Turn keeping ``name`` off (a session closed on purpose stays closed) or back on."""
    store = dflt_store() if store is None else store
    if not NAME.match(name or ""):
        raise ValueError(f"{name!r} is not a session name")
    stamp = _iso(now or datetime.now(timezone.utc))
    doc = {"v": VERSION, "name": name, "checked_at": stamp}
    doc["state"] = "restarting" if on else "off"
    if not on:
        doc["off_since"] = stamp
    store[name] = doc
    return doc


def cannot(
    name: str,
    why: str,
    *,
    notify: Callable[[str, str], Any],
    meant: bool = False,
    store: MutableMapping[str, dict] | None = None,
    now: datetime | None = None,
    after: float = CANNOT_AFTER_S,
) -> None:
    """Say once that ``name`` is not kept because of a mistake in its settings (#743): a
    scheduler's error line is read by no one. Another mistake is said again, and so is
    the same one after a tick that worked; a push that did not go out is tried again.

    Only for a name that was kept before, or that the settings name (``meant``): not for
    one mistyped in a shell. And only when no tick worked within ``after`` seconds: a
    scheduler whose line says enough keeps it well while someone types a bare ``keep``.
    Never raises, since the mistake itself is about to be. Call it under the name's lock."""
    if not NAME.match(name or ""):
        return
    store = dflt_store() if store is None else store
    why = _one_line(why)
    try:
        doc = store.get(name)
        if doc is None and not meant:
            return
        doc = dict(doc or {"v": VERSION, "name": name})
        worked = _at(doc.get("checked_at"))
        since = (now or datetime.now(timezone.utc)) - worked if worked else None
        if (
            doc.get("state") == "off"
            or doc.get("cannot") == why
            or (since is not None and 0 <= since.total_seconds() < after)
        ):
            return
        # noted first: a store that cannot be written must not mean a push at every tick
        store[name] = {**doc, "cannot": why}
        told = notify(
            f"{name} is not being kept",
            f"The keeper cannot run for {name}, so a stop of it would not be noticed: {why}",
        )
        if told is False:
            store[name] = doc
    except Exception:  # noqa: BLE001 -- see above
        return


def reset(
    name: str,
    *,
    store: MutableMapping[str, dict] | None = None,
    now: datetime | None = None,
) -> dict:
    """Forget the tries, so the next tick tries again at once (after ``gave_up``)."""
    return switch(name, on=True, store=store, now=now)


def down(store: MutableMapping[str, dict] | None = None) -> list[dict]:
    """Every kept session that is not running, oldest outage first: what the page says.
    A session turned ``off`` is not down: it was closed on purpose."""
    store = dflt_store() if store is None else store
    found = []
    for name in list(store):
        try:
            doc = store[name]
        except KeyError:
            continue
        if doc.get("state") in ("restarting", "gave_up") and doc.get("down_since"):
            found.append(dict(doc))
    return sorted(found, key=lambda d: str(d.get("down_since")))


def line(doc: dict) -> str:
    """What the page and the CLI say about one kept session that is not running.

    >>> print(line({'name': 'cn-mac', 'state': 'restarting', 'tries': 2,
    ...             'down_since': '2026-12-09T08:00:00Z', 'next_try': '2026-12-09T08:05:00Z'}))
    cn-mac is not running since 08:00 UTC: 2 restart(s) tried, the next at 08:05 UTC. Messages to it are held for the courier's hold, then marked not delivered.
    """
    name = doc.get("name", "?")
    since = _hhmm(doc.get("down_since"))
    tries = doc.get("tries", 0)
    if doc.get("state") == "gave_up":
        return (
            f"{name} is not running since {since}: {tries} restarts did not hold, so the keeper "
            f"stopped. {HELD_WORDS} To try again: crowsnest keep {name} --reset"
        )
    if doc.get("no_login"):
        return f"{name} is not running since {since}: {doc['no_login']}. {HELD_WORDS}"
    if not tries:
        return f"{name} is not running since {since}: restarting it. {HELD_WORDS}"
    return (
        f"{name} is not running since {since}: {tries} restart(s) tried, the next at "
        f"{_hhmm(doc.get('next_try'))}. {HELD_WORDS}"
    )


# --------------------------------------------------------------------------------------
# A leftover tmux pane


def _tmux(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["tmux", *args], capture_output=True, text=True, timeout=10, check=False
    )


def set_aside_pane(
    name: str,
    *,
    now: datetime | None = None,
    grace: float = DFLT_STALE_PANE_S,
    claude_in: Callable[[list[int]], bool] | None = None,
) -> str:
    """Rename a leftover tmux session called ``name`` out of a restart's way.

    ``''`` when there is none (or no tmux). Raises ``ValueError`` when it must stay: it
    is younger than ``grace`` seconds (a start may still be registering), or a
    ``claude`` process runs in one of its panes (``claude_in``, default
    :func:`_claude_under`), whatever the registry says. Never kills anything.
    """
    from crowsnest.spawn import tmux_exact

    if not shutil.which("tmux"):
        return ""
    got = _tmux("display-message", "-p", "-t", tmux_exact(name), "#{session_created}")
    if got.returncode != 0:
        return ""  # no such session
    now = now or datetime.now(timezone.utc)
    try:
        age = now.timestamp() - float(got.stdout.strip())
    except ValueError:
        age = 0.0
    if age < grace:
        raise ValueError(
            f"tmux session {name!r} is {int(age)}s old: a start may still be registering"
        )
    panes = _tmux("list-panes", "-s", "-t", tmux_exact(name), "-F", "#{pane_pid}")
    pids = [int(p) for p in panes.stdout.split() if p.isdigit()]
    if (claude_in or _claude_under)(pids):
        raise ValueError(
            f"a claude process runs in tmux session {name!r} but no live session is "
            "registered by that name: not restarting beside it"
        )
    new = f"{name}-stale-{now.astimezone(timezone.utc):%Y%m%dT%H%M%S}"
    moved = _tmux("rename-session", "-t", tmux_exact(name), new)
    if moved.returncode != 0:
        raise ValueError(
            f"tmux session {name!r} could not be renamed: {moved.stderr.strip()}"
        )
    return new


def _claude_under(
    roots: list[int], *, table: Callable[[], list[tuple[int, int, str]]] | None = None
) -> bool:
    """Whether a ``claude`` process runs at or under any of ``roots``, read from the
    process table's command lines (:func:`crowsnest.guard._is_claude`), never from a pid
    being alive: on macOS that is every pane's shell. A table that cannot be read raises
    ``ValueError``: doubt keeps the pane where it is.

    >>> rows = [(10, 1, '-zsh'), (11, 10, '/h/.local/bin/claude --resume x'), (20, 1, 'bash')]
    >>> _claude_under([10], table=lambda: rows), _claude_under([20], table=lambda: rows)
    (True, False)
    """
    from crowsnest.guard import _is_claude
    from crowsnest.lineage import _process_table

    rows = (table or _process_table)()
    if not rows:
        raise ValueError("the process table could not be read: the pane stays")
    children: dict[int, list[int]] = {}
    command: dict[int, str] = {}
    for pid, ppid, cmd in rows:
        children.setdefault(ppid, []).append(pid)
        command[pid] = cmd
    seen, todo = set(), list(roots)
    while todo:
        pid = todo.pop()
        if pid in seen:
            continue
        seen.add(pid)
        if pid in command and _is_claude(
            [part.encode() for part in command[pid].split()]
        ):
            return True
        todo.extend(children.get(pid, ()))
    return False
