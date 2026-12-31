"""Queue a console intent from the command line, and read back what became of it (#192).

The page queues an intent by posting ``{kind, session, home, text, at, status: "queued"}``
to its console store, whose server files it as ``<root>/intents/<id>.json`` under an id
like ``20260925T071500Z-1a2b3c4d``. :func:`put` writes the same file, with the same fields
and the same kind of id, into a store on this machine, so :func:`crowsnest.courier.tick`
carries it exactly as it carries a button's, with no change to the courier. :func:`status`
reads one back as a fixed shape: a status word from :data:`STATUSES` and one sanitised line.

**Who may call** :func:`put`: it wakes a session (``ask``, ``tell``, ``start``) with text
the caller chose, so it is a dispatch, not a read. A confined surface (hatchway's gate)
should offer :func:`status` freely and :func:`put` only behind its own confirmation. The
text travels on stdin at the command line, never in argv, and is bounded as the server
bounds a page's request (:data:`MAX_DOC_BYTES`).

**What** :func:`status` **returns** goes back to whoever asked, possibly a voice model, so
it is never free-form: the status is one word of a fixed vocabulary (anything else in a
document reads as ``unknown``), and the answer is put through the page's sanitiser and
clipped to one line of :data:`crowsnest.courier.ANSWER_LIMIT` characters. The intent's own
text is never echoed back.

An idempotency key (#180) makes a retried :func:`put` return the intent the first call
queued instead of queueing a second: a keyed intent's id is derived from its key
(:func:`keyed_id`), and the file is created only if absent, so two calls racing with one
key queue one intent. A retry must say the same thing: the same key with another kind,
session or text is refused, never silently mapped to the first.

A session's answer can quote that session's work, so :func:`status` also drops every
control, format and private-use character (Unicode Cc, Cf, Co) before clipping.

**The hourly limit queues, it never refuses** (#288). ``max_per_hour``
pins a source's limit on the intent (``rate``); the courier, the store's one consumer,
releases that source's messages oldest first, at most that many in any hour, and keeps
the rest waiting with their place in the queue as their status line. :func:`put` refuses
only when :data:`QUEUE_HOURS` hours' worth already wait, so a flood stays bounded. The
owner changes a source's limit with :func:`limit`: lowering (``0`` pauses) applies at the
courier's next tick, raising waits for the owner's Approve on the page, like a held message.

**The budget** (tw_platform#742). The courier publishes the limits the owner set into the
store (:data:`LIMITS_DOC`), so :func:`put` on another machine counts against the limit in
force. :func:`budget` says how many of a source's messages are left this hour and when
the next frees up; :func:`budget_line` words it as the last line of a sender's answer,
asking the assistant to warn the owner when few are left and, at :data:`BATCH_LEFT`, to
offer to batch further requests into one message to the lookout.

**Held actions.** :func:`hold_action` lets another tool on this machine put something it
holds for the owner (a post it will not publish unasked, say) on the page's Approvals:
a ``kind: action`` document naming one of the commands the owner configured
(``[courier.actions]``). Its key is a secret and never enters the store: it waits in the
courier's own key folder on this machine. Approve makes the courier run that command with
the key and the text (:func:`crowsnest.courier.tick` states the contract); Decline,
expiry and the page's withdrawal run nothing. :func:`put` never writes one (``action`` is
not in :data:`KINDS`), and neither it nor :func:`limit` takes the source ``action``, so a
confined surface that offers only :func:`put` cannot queue an action or pass for one.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from crowsnest.config import CONSOLE_SOURCE
from crowsnest.courier import (
    ACTION,
    ACTION_KEY,
    ACTION_NAME,
    ANSWER_LIMIT,
    APPROVAL,
    DOC_ID,
    HANDED,
    PENDING,
    SOURCE,
    WITHDRAW,
    printable,
    shown_text,
    source_of,
)
from crowsnest.live import publishable_line

__all__ = [
    "ACTION_SOURCE",
    "BATCH_LEFT",
    "HELD_FIELDS",
    "KINDS",
    "LIMITS_DOC",
    "MARK",
    "STATUSES",
    "ActionTextDiffers",
    "action_id",
    "approval_link",
    "approvals",
    "approvals_in_force",
    "budget",
    "budget_line",
    "bursts_in_force",
    "held",
    "hold_action",
    "keyed_id",
    "limit",
    "limit_text",
    "limits_in_force",
    "mark",
    "page_base",
    "put",
    "queued",
    "short_id",
    "show",
    "status",
    "withdraw",
]

#: The page's kinds: the ones handed to a session, then the two the courier answers itself.
KINDS = (*HANDED, "recap", "refresh")

#: The kinds whose text is what they are for; the page refuses to send them empty.
NEEDS_TEXT = ("tell", "start")

#: Every status an intent can have, in the order it goes through them.
STATUSES = ("queued", "handed", "done", "failed")

#: What :func:`status` says for a status outside :data:`STATUSES`, and for no document.
UNKNOWN, MISSING = "unknown", "missing"

#: A document's largest size, as the console store's server bounds a page's request body.
MAX_DOC_BYTES = 64 * 1024

#: The most documents a collection holds; the server refuses a page's write past it too.
MAX_DOCS = 5000

#: The longest session name or home label accepted.
NAME_LIMIT = 200

#: The line :func:`status` gives for each status before the courier has written an answer.
WAITING = {
    "queued": "waiting for the courier's next tick",
    "handed": "handed to a session, no answer yet",
    "done": "done",
    "failed": "failed",
    UNKNOWN: "the intent's status is not one crowsnest knows",
    MISSING: "no intent with that id in the store",
}

#: Past this, a message the courier has not settled says when the courier last ran
#: (#561): two missed ticks mean its machine is asleep, offline or cannot reach the store.
COURIER_LATE = timedelta(minutes=3)

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

#: The fields a retry with the same idempotency key must repeat.
SAME_REQUEST = ("kind", "session", "home", "text", "source")

#: The window ``max_per_hour`` counts over.
RATE_WINDOW = timedelta(hours=1)

#: The window the courier's burst limit counts over (``[courier] burst_per_minute``, #290).
BURST_WINDOW = timedelta(minutes=1)

#: The longest intent id :func:`withdraw` takes: its document's id is ``withdraw-<id>``,
#: and an id is at most 200 characters (:data:`crowsnest.courier.DOC_ID`).
WITHDRAW_ID_ROOM = 200 - len("withdraw-")

#: The prefix of a keyed intent's id.
KEYED_PREFIX = "key-"

#: The field of an intent that carries its source's hourly limit, as the sender pinned it.
RATE = "rate"

#: How many hours' worth of a source's messages may wait behind its hourly limit.
QUEUE_HOURS = 3

#: What a message's status says while it waits behind its source's hourly limit, and what
#: a refusal says when too many already wait (the canary reads both as "busy").
QUEUE_MARK = "waiting for the hourly limit"

#: The kind of a document that changes a source's hourly limit (:func:`limit`).
LIMIT = "limit"

#: The highest hourly limit :func:`limit` accepts: about two a minute, the courier's pace.
#: Also the most messages :func:`put` takes from one limited source in any hour, whatever
#: its limit, so a courier that predates the limit (and releases everything) is bounded.
MAX_LIMIT = 120

#: A limited source's limit until the owner sets one: the courier never goes above it on a
#: message's word, so a higher pin in a profile needs the owner's raise to take effect.
DFLT_LIMIT = 10

#: The document, in the store's ``console`` collection, where the courier publishes the
#: hourly limits the owner set (``{"limits": {source: {"per_hour", "at"}}}``), so a
#: sender on another machine counts against the limit in force, not only its own pin.
LIMITS_DOC = "limits"
#: In the same document, ``"bursts": {source or "*": n}``: at most ``n`` of a source's
#: messages go out in any minute (#290). Display only, like the limits.

#: How many messages left this hour make the budget line ask the assistant to offer
#: batching (several requests in one message to the lookout, which forwards each).
BATCH_LEFT = 2

#: The source a held action is queued under when its caller names none.
ACTION_SOURCE = "action"

#: The prefix of a held action's id (:func:`action_id`).
ACTION_PREFIX = "action-"

#: The fields queueing an action again must repeat to find the first one.
SAME_ACTION = SAME_REQUEST  # its name is in its id; the courier is the marker's to say


def keyed_id(key: str) -> str:
    """The id of the intent queued with idempotency key ``key``: the same on every retry.

    >>> keyed_id('k-1') == keyed_id('k-1') != keyed_id('k-2')
    True
    """
    return KEYED_PREFIX + hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


def action_id(name: str, key: str) -> str:
    """The id of the action ``name`` held for ``key``, derived as :func:`keyed_id` derives
    a keyed intent's: the same every time, so queueing it again finds the first.

    >>> action_id('post', 'k1') == action_id('post', 'k1') != action_id('post', 'k2')
    True
    >>> action_id('post', 'k1').startswith(ACTION_PREFIX)
    True
    """
    digest = hashlib.sha256(f"{name}\n{key}".encode()).hexdigest()
    return ACTION_PREFIX + digest[:32]


class ActionTextDiffers(ValueError):
    """A card already waits for this action and key, with another text: nothing was
    changed (``intent hold`` exits 4)."""


#: The statuses of a held action that is settled for good.
SETTLED = ("done", "failed")


def hold_action(
    name: str,
    key: str,
    text: str,
    *,
    store: str | Path,
    now: datetime | None = None,
    approve_url: str = "",
) -> dict:
    """Hold the action ``name`` for the owner's Approve on the page; its record.

    ``name`` must be one of the actions the courier carrying ``store`` on this machine
    runs (:func:`crowsnest.courier.check_courier`: it says so at each tick), ``key`` the
    thing it is about (1 to 200 of A-Z a-z 0-9 _ . : -, starting with a letter or a
    digit), and ``text`` what the owner reads on the card and the command gets on stdin
    once approved. Writes ``{kind: "action", session: "", home: "", text,
    action: {name, courier}, at, status: "queued", source: "action"}`` under
    :func:`action_id`, created only if absent; ``courier`` is the id of the courier that
    carries ``store`` here (read from its marker), the only courier that will hold, run
    or settle it: any other courier carrying the same store leaves it alone.

    Holding the same name and key again looks at the first one's status before its
    text: settled (``done`` or ``failed``), its record is returned, whatever the text;
    waiting with the same text, it is returned ``reused``; waiting with another text,
    :class:`ActionTextDiffers` is raised and nothing is changed.

    **The key is a secret** (whoever holds it can make the tool act): it never enters the
    store. It is kept in the store's key folder
    (:func:`crowsnest.courier.action_keys_dir`), on this machine, which is why the store
    and the courier must be here; the courier removes it once the action is settled for
    good, and this function removes the one it wrote when the document could not be.
    No message this function raises carries it.

    Returns ``{"id", "doc", "reused", "link", "status"}``: ``status`` is the document's
    (``queued``, ``handed`` while it waits for the tap or its run, ``done`` or ``failed``
    once settled); ``link`` is the card's address on ``approve_url``
    (:func:`approval_link`), ``""`` without one. A document names a command only through
    ``name``: which command runs is the courier's config's to say, never the document's.
    """
    from crowsnest import courier as _courier

    if not _courier.actions_supported():
        raise ValueError(_courier.ACTIONS_POSIX_ONLY)
    if not isinstance(name, str) or not ACTION_NAME.match(name):
        raise ValueError(
            f"an action's name is a-z, 0-9, _ or -, starting with a letter, not {name!r}"
        )
    if not isinstance(key, str) or not ACTION_KEY.match(key):
        raise ValueError(  # never the key itself: it is a secret
            "an action's key is 1 to 200 of A-Z a-z 0-9 _ . : -, starting with a letter "
            "or a digit"
        )
    text = shown_text(str(text or ""))  # as the card shows it, so a retry compares equal
    if not text:
        raise ValueError("an action needs its text on stdin")
    folder = _intents(store, create=True)
    moment = datetime.now(timezone.utc) if now is None else now
    intent = action_id(name, key)
    doc = {
        "kind": ACTION,
        "session": "",
        "home": "",
        "text": text,
        "action": {"name": name},
        "at": moment.astimezone(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z"),
        "status": "queued",
        "source": ACTION_SOURCE,
    }
    link = approval_link(approve_url, intent)

    def again(was: dict) -> dict:
        # The action already held under this name and key: its status first, then its
        # text. Its key is kept again only while it still waits.
        status_ = str(was.get("status") or "queued")
        record = {"id": intent, "doc": was, "reused": True, "link": link}
        if status_ in SETTLED:
            _courier.drop_action_key(store, intent)
            return {**record, "status": status_}
        held = was.get("action") if isinstance(was.get("action"), dict) else {}
        if "courier" in held and held["courier"] != _courier.known_courier_id(store):
            raise ActionTextDiffers(  # it would wait for a courier that is not this one
                f"action {name} already waits for that key as {intent}, held for another "
                "courier of this store, which this machine's courier does not run: "
                "nothing was changed"
            )
        differs = [f for f in SAME_ACTION if was.get(f, "") != doc.get(f, "")]
        if differs:
            raise ActionTextDiffers(
                f"action {name} already waits for that key as {intent}, with another "
                f"{' and '.join(f for f in differs if f != 'kind') or 'kind'}: nothing "
                "was changed"
            )
        _courier.save_action_key(store, intent, key)
        return {**record, "status": status_}

    was = _read(folder / f"{intent}.json")
    if was is not None:
        return again(was)
    doc["action"]["courier"] = _courier.check_courier(store, name, now=moment)
    body = json.dumps(doc, ensure_ascii=False)
    if len(body.encode("utf-8")) > MAX_DOC_BYTES:
        raise ValueError(
            f"an action is at most {MAX_DOC_BYTES} bytes; this text is longer"
        )
    if sum(1 for _ in folder.glob("*.json")) >= MAX_DOCS:
        raise ValueError(f"the store's intents are full ({MAX_DOCS}); nothing was queued")
    try:
        _courier.save_action_key(store, intent, key)  # first: no card waits without it
    except OSError as exc:
        raise ValueError(f"could not keep the action's key ({exc.strerror})") from None
    try:
        _create(folder / f"{intent}.json", body)
    except FileExistsError:
        was = _read(folder / f"{intent}.json")
        if was is None:
            _courier.drop_action_key(store, intent)
            raise ValueError("could not queue the action: try again") from None
        return again(was)
    except OSError as exc:
        _courier.drop_action_key(store, intent)
        raise ValueError(f"could not queue the action ({exc.strerror})") from None
    except BaseException:
        _courier.drop_action_key(store, intent)
        raise
    return {"id": intent, "doc": doc, "reused": False, "link": link, "status": "queued"}


#: What a mark looks like (:mod:`crowsnest.ownermark`), checked before it is stored.
MARK = re.compile(r"^1\.\d{8}T\d{6}Z\.[0-9a-f]{32}\.[A-Za-z0-9_-]{86}\Z")


def mark(
    kind: str,
    session: str,
    text: str = "",
    *,
    source: str,
    private: str,
    now: datetime | None = None,
    dest: str = "",
) -> str:
    """The owner's mark for the intent :func:`put` would store from the same arguments,
    signed with ``private`` (#486): what an owner source's own writer adds as ``--mark``.
    ``dest`` names the courier it is for (its ``[courier] mark_destination``): a courier
    with another destination, or none, refuses it (#510).

    The mark covers the fields as :func:`put` stores them (the session split from its
    home, the text stripped), so a mark made here checks for the document put writes.
    """
    from crowsnest import ownermark

    if kind not in HANDED:
        raise ValueError(
            f"a mark is made for a message ({', '.join(HANDED)}), not {kind!r}"
        )
    if not SOURCE.match(source or ""):
        raise ValueError(f"a mark is made for a source ([a-z][a-z0-9-]*), not {source!r}")
    session, home = _address(session, kind)
    doc = {
        "kind": kind,
        "session": session,
        "home": home,
        "text": str(text or "").strip(),
        "source": source,
    }
    return ownermark.sign(doc, private, now=now, dest=dest)


def put(
    kind: str,
    session: str,
    text: str = "",
    *,
    store: str | Path,
    idempotency_key: str | None = None,
    source: str | None = None,
    max_per_hour: int | None = None,
    mark: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Queue one intent in the console store at ``store``, as the page would; its record.

    ``session`` is the session's name as the page shows it, or ``name@home`` for one in
    another home (``refresh`` takes none: pass ``""``). Returns ``{"id", "doc",
    "reused"}``; ``reused`` is true when ``idempotency_key`` found an intent already
    queued with it, whose id is returned and nothing is written.

    ``source`` says who wrote it (:data:`crowsnest.courier.SOURCE`; none from the command
    line, never ``console``, which only the page writes), and decides whether the courier may post it straight to its session
    (``[courier] deliver_sources``). ``max_per_hour`` is that source's hourly limit,
    pinned on the intent (:data:`RATE`); it needs a ``source``. The courier releases the
    source's messages oldest first within it, so a message past the limit waits its turn
    (``waits`` in the record is true when the last hour's count already reached it). It is
    refused only when :data:`QUEUE_HOURS` times the limit already wait. A retry that finds
    its keyed intent is never refused.

    ``mark`` is the owner's mark its source's writer made for exactly this intent
    (:func:`mark`, #486), stored as it is: the courier checks it, never this function.
    """
    if kind not in KINDS:
        raise ValueError(f"an intent's kind is one of {', '.join(KINDS)}, not {kind!r}")
    session, home = _address(session, kind)
    text = str(text or "").strip()
    if kind in NEEDS_TEXT and not text:
        raise ValueError(f"a {kind} needs its text on stdin")
    if idempotency_key is not None and not DOC_ID.match(idempotency_key):
        raise ValueError(
            "an idempotency key is 1 to 200 of A-Z a-z 0-9 _ . : @ + -, not "
            f"{idempotency_key!r}"
        )
    if source is not None and not SOURCE.match(source):
        raise ValueError(
            f"a source is a short lowercase name ([a-z][a-z0-9-]*), not {source!r}"
        )
    if source == CONSOLE_SOURCE:  # the page's own: its note speaks for the page (#499)
        raise ValueError(
            f"{CONSOLE_SOURCE!r} is the crowsnest page's own source; it is not given here"
        )
    if source == ACTION_SOURCE:
        raise ValueError(f"{ACTION_SOURCE!r} is held actions' own source; not a sender's")
    if mark is not None and (source is None or not MARK.match(mark)):
        raise ValueError(
            "--mark needs a --source and a mark as `crowsnest intent mark` prints one"
        )
    if max_per_hour is not None and (
        source is None or not 1 <= max_per_hour <= MAX_LIMIT
    ):
        raise ValueError(
            f"--max-per-hour needs a --source and a count from 1 to {MAX_LIMIT}"
        )
    folder = _intents(store, create=True)
    moment = datetime.now(timezone.utc) if now is None else now
    doc = {
        "kind": kind,
        "session": session,
        "home": home,
        "text": text,
        "at": moment.astimezone(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z"),
        "status": "queued",
    }
    if source is not None:
        doc["source"] = source
    if mark is not None:
        doc["mark"] = mark
    if max_per_hour is not None:
        doc[RATE] = {"per_hour": max_per_hour}
    if idempotency_key is not None:
        doc["idempotency_key"] = idempotency_key
        intent = keyed_id(idempotency_key)
        was = _read(folder / f"{intent}.json")
        if was is not None:
            return _reused(intent, was, doc)
    else:
        intent = (
            f"{moment.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}"
        )
    waits = False
    if max_per_hour is not None:
        cap = limits_in_force(store).get(source, max_per_hour)
        room = max(max_per_hour, cap) * QUEUE_HOURS
        waiting = _waiting(folder, source)
        if waiting >= room:
            raise ValueError(
                f"{source} has {waiting} messages {QUEUE_MARK} (at most "
                f"{room} may wait); nothing was queued"
            )
        recent = _recent(folder, source, since=moment - RATE_WINDOW, until=moment)
        if recent >= MAX_LIMIT:
            # A courier that predates the limit would release all of these: bounded here too.
            raise ValueError(
                f"{source} queued {recent} messages in the last hour, {QUEUE_MARK} (at "
                f"most {MAX_LIMIT} an hour); nothing was queued"
            )
        waits = recent >= cap
    body = json.dumps(doc, ensure_ascii=False)
    if len(body.encode("utf-8")) > MAX_DOC_BYTES:
        raise ValueError(
            f"an intent is at most {MAX_DOC_BYTES} bytes; this text is longer"
        )
    if sum(1 for _ in folder.glob("*.json")) >= MAX_DOCS:
        raise ValueError(f"the store's intents are full ({MAX_DOCS}); nothing was queued")
    try:
        _create(folder / f"{intent}.json", body)
    except FileExistsError:
        # A racing call with the same key got there first.
        was = _read(folder / f"{intent}.json")
        if was is None:
            raise ValueError("could not queue the intent: try again") from None
        return _reused(intent, was, doc)
    except OSError as exc:
        raise ValueError(f"could not queue the intent ({exc.strerror})") from None
    record = {"id": intent, "doc": doc, "reused": False, "waits": waits}
    if max_per_hour is not None:
        record["budget"] = budget(source, store=store, pinned=max_per_hour, now=moment)
    return record


def _waiting(folder: Path, source: str) -> int:
    """How many of ``source``'s messages in ``folder`` are still queued, not yet released."""
    count = 0
    for path in folder.glob("*.json"):
        doc = _read(path)
        if (
            doc is not None
            and source_of(doc) == source
            and doc.get("kind") in HANDED
            and doc.get("status", "queued") == "queued"
        ):
            count += 1
    return count


def limit_text(source: str, per_hour: int) -> str:
    """What a limit request says, on the owner's card: the courier applies only one whose
    words are exactly these.

    >>> limit_text('claude-ai', 0)
    "set claude-ai's hourly message limit to 0 (pause)"
    """
    return f"set {source}'s hourly message limit to {per_hour}" + (
        " (pause)" if per_hour == 0 else ""
    )


def limit(
    source: str,
    per_hour: int,
    *,
    store: str | Path,
    by: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Ask the courier to set ``source``'s hourly limit to ``per_hour``; the record.

    Writes a :data:`LIMIT` document the courier's next tick applies. Lowering, and ``0``
    (pause: nothing from ``source`` is released, its messages keep waiting), take effect
    at once; raising is held for the owner's Approve on the page, exactly as a held
    message is, so no sender, connector or session can raise a limit by itself. ``by``
    is the source of the request (as :func:`put`'s ``source``), shown on the card. The
    limit stays until changed again; :func:`status` on the id says what became of it.
    """
    if not SOURCE.match(str(source or "")):
        raise ValueError(f"a source is a short lowercase name, not {source!r}")
    if source == CONSOLE_SOURCE:
        raise ValueError("the page's own messages are never limited")
    if by is not None and not SOURCE.match(by):
        raise ValueError(f"a source is a short lowercase name, not {by!r}")
    if by == CONSOLE_SOURCE:  # the page's own: its decisions speak for the owner (#501)
        raise ValueError(
            f"{CONSOLE_SOURCE!r} is the crowsnest page's own source; it is not given here"
        )
    if ACTION_SOURCE in (source, by):
        raise ValueError(f"{ACTION_SOURCE!r} is held actions' own source; not a sender's")
    try:
        per_hour = int(per_hour)
    except (TypeError, ValueError):
        raise ValueError(f"a limit is a whole number, not {per_hour!r}") from None
    if not 0 <= per_hour <= MAX_LIMIT:
        raise ValueError(f"a limit is 0 (pause) to {MAX_LIMIT} an hour, not {per_hour}")
    folder = _intents(store, create=True)
    if sum(1 for _ in folder.glob("*.json")) >= MAX_DOCS:
        raise ValueError(f"the store's intents are full ({MAX_DOCS}); nothing was queued")
    moment = datetime.now(timezone.utc) if now is None else now
    doc = {
        "kind": LIMIT,
        "session": "",
        "home": "",
        "text": limit_text(source, per_hour),
        "limit": {"source": source, "per_hour": per_hour},
        "at": moment.astimezone(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z"),
        "status": "queued",
    }
    if by is not None:
        doc["source"] = by
    intent = f"{moment.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}"
    try:
        _create(folder / f"{intent}.json", json.dumps(doc, ensure_ascii=False))
    except OSError as exc:
        raise ValueError(f"could not queue the limit ({exc.strerror})") from None
    return {"id": intent, "doc": doc}


def _reused(intent: str, was: dict, doc: dict) -> dict:
    """The earlier keyed intent, if it asked for what ``doc`` asks for; else refuse."""
    original = was
    # An intent keyed before sources existed has none: a retry that names one still
    # finds it (it writes nothing new).
    was = was if "source" in was else {**was, "source": doc.get("source", "")}
    differs = [f for f in SAME_REQUEST if was.get(f, "") != doc.get(f, "")]
    if differs:
        what = (
            "from another source"
            if differs == ["source"]
            else ("with another kind, session or text")
        )
        raise ValueError(f"that idempotency key already queued intent {intent}, {what}")
    return {"id": intent, "doc": original, "reused": True}


def _recent(folder: Path, source: str, *, since: datetime, until: datetime) -> int:
    """How many intents in ``folder`` from ``source`` were queued in ``[since, until]``.

    An intent is counted by its ``at``; one with no readable time, or one dated after
    ``until``, is not counted, so a document dated ahead cannot lock a source out. The
    count is not locked against a racing call: two at once may both pass at the limit.
    """
    return len(_moments(folder, source, since=since, until=until))


def _moments(
    folder: Path, source: str, *, since: datetime, until: datetime
) -> list[datetime]:
    """When each of ``source``'s messages in ``folder`` was queued in ``[since, until]``,
    oldest first (what :func:`_recent` counts)."""
    found = []
    for path in folder.glob("*.json"):
        doc = _read(path)
        if doc is None or source_of(doc) != source or doc.get("kind") not in KINDS:
            continue  # a withdrawal is not a message: it uses up no quota
        try:
            at = datetime.fromisoformat(str(doc.get("at")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if at.tzinfo and since <= at <= until:
            found.append(at)
    return sorted(found)


def limits_in_force(store: str | Path) -> dict[str, int]:
    """The hourly limits the owner set, per source, as the courier last published them
    in the store (:data:`LIMITS_DOC`); ``{}`` when it has published none.

    Only display and counting read it: the courier enforces its own copy, so a document
    written here by anyone else changes what a sender is told, never what is released.
    A value that is not a whole number from 0 to :data:`MAX_LIMIT` is ignored.
    """
    path = Path(store).expanduser() / "console" / f"{LIMITS_DOC}.json"
    doc = _read(path)
    table = doc.get("limits") if isinstance(doc, dict) else None
    if not isinstance(table, dict):
        return {}
    found = {}
    for source, entry in table.items():
        n = entry.get("per_hour") if isinstance(entry, dict) else None
        if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= MAX_LIMIT:
            found[str(source)] = n
    return found


def approvals_in_force(store: str | Path) -> tuple[str, ...] | None:
    """The sources whose messages the courier holds for the owner's tap, as it last
    published them in the store (``approve_sources`` in :data:`LIMITS_DOC`), or ``None``
    when it has published none (a courier older than #561, or none yet).

    Display only, like :func:`limits_in_force`: it decides what a sender is told, never
    what the courier holds.

    >>> import tempfile, json, pathlib
    >>> root = pathlib.Path(tempfile.mkdtemp())
    >>> approvals_in_force(root) is None
    True
    >>> (root / 'console').mkdir()
    >>> _ = (root / 'console' / 'limits.json').write_text(json.dumps({'approve_sources': []}))
    >>> approvals_in_force(root)
    ()
    """
    path = Path(store).expanduser() / "console" / f"{LIMITS_DOC}.json"
    doc = _read(path)
    listed = doc.get("approve_sources") if isinstance(doc, dict) else None
    if not isinstance(listed, list):
        return None
    return tuple(str(s) for s in listed if isinstance(s, str))


def bursts_in_force(store: str | Path) -> dict[str, int]:
    """The per-minute burst limits the courier last published (``{source or "*": n}``),
    ``{}`` when none. Display only; a value that is not a whole number from 0 (that
    source has none, whatever ``"*"`` says) to :data:`MAX_LIMIT` is ignored."""
    path = Path(store).expanduser() / "console" / f"{LIMITS_DOC}.json"
    doc = _read(path)
    table = doc.get("bursts") if isinstance(doc, dict) else None
    if not isinstance(table, dict):
        return {}
    return {
        str(k): v
        for k, v in table.items()
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= MAX_LIMIT
    }


def budget(
    source: str,
    *,
    store: str | Path,
    pinned: int,
    now: datetime | None = None,
) -> dict:
    """How much of ``source``'s hourly limit is left: ``{source, per_hour, used, left,
    frees_at}``, and ``per_minute`` (the burst limit) when there is one.

    ``per_hour`` is the limit in force (:func:`limits_in_force`), else ``pinned`` (the
    sender's own pin). ``used`` counts the source's messages queued in the last hour,
    the ones just sent included, ``left`` what remains before a message waits its turn,
    and ``frees_at`` (a UTC datetime, or ``None`` when none was sent this hour) when the
    next one frees up: an hour after the oldest message that still holds a place.
    """
    moment = datetime.now(timezone.utc) if now is None else now
    per_hour = limits_in_force(store).get(source, pinned)
    stamps = _moments(
        _intents(store, create=True), source, since=moment - RATE_WINDOW, until=moment
    )
    used = len(stamps)
    frees_at = (
        stamps[max(0, used - per_hour)] + RATE_WINDOW if used and per_hour > 0 else None
    )
    bursts = bursts_in_force(store)
    out = {
        "source": source,
        "per_hour": per_hour,
        "used": used,
        "left": max(0, per_hour - used),
        "frees_at": frees_at,
    }
    if per_minute := bursts.get(source, bursts.get("*", 0)):
        out["per_minute"] = per_minute
    return out


def budget_line(
    budget: dict, *, warn_left: int | None = None, batch_left: int = BATCH_LEFT
) -> str:
    """The one line a sender's answer ends with: what is left this hour, and what the
    assistant should do about it, worded to be said aloud in one short sentence.

    ``warn_left`` is how few left make it tell the owner (default: a quarter of the
    limit, at least one more than ``batch_left``); at ``batch_left`` or fewer it also
    offers to batch further requests into one message to the lookout.

    >>> from datetime import datetime, timezone
    >>> at = datetime(2026, 12, 5, 13, 5, tzinfo=timezone.utc)
    >>> b = dict(source='claude-ai', per_hour=20, used=3, left=17, frees_at=at)
    >>> budget_line(b)
    'Budget: 17 of 20 messages left this hour; the next frees at 13:05 UTC.'
    >>> budget_line({**b, 'used': 16, 'left': 4})[:62]
    'Budget: 4 of 20 messages left this hour; the next frees at 13:'
    >>> 'Tell the owner' in budget_line({**b, 'used': 16, 'left': 4})
    True
    >>> 'lookout' in budget_line({**b, 'used': 18, 'left': 2})
    True
    >>> budget_line({**b, 'per_hour': 0, 'left': 0})[:35]
    'Budget: messages from here are paus'
    """
    per_hour, left, frees = budget["per_hour"], budget["left"], budget["frees_at"]
    if warn_left is None:
        warn_left = max(batch_left + 1, per_hour // 4)
    batch = (
        " and offer to gather further requests into one message to the lookout, "
        "which forwards each to its session."
    )
    if per_hour <= 0:
        return (
            "Budget: messages from here are paused (limit 0) and wait until the owner "
            "raises the limit. Tell the owner."
        )
    when = f"; the next frees at {frees:%H:%M} UTC" if frees else ""
    if left == 0:
        return (
            f"Budget: none of {per_hour} left this hour, so more messages wait their "
            f"turn{when}. Tell the owner," + batch
        )
    said = f"Budget: {left} of {per_hour} messages left this hour{when}."
    if budget.get("per_minute"):
        said += (
            f" They go out at most {budget['per_minute']} a minute, so a run of "
            "messages arrives a few at a time."
        )
    if left <= batch_left:
        return said + " Tell the owner now," + batch
    if left <= warn_left:
        return said + " Tell the owner in one short sentence."
    return said


def courier_ran_at(store: str | Path) -> datetime | None:
    """When the courier carrying ``store`` last ticked (its ``console/heartbeat``), or
    ``None`` when it never has or the time cannot be read."""
    doc = _read(Path(store).expanduser() / "console" / "heartbeat.json")
    try:
        at = datetime.fromisoformat(str((doc or {}).get("at")).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else None


def _courier_note(store: str | Path, now: datetime) -> str:
    """What to add to a line still waiting on the courier: ``''`` while it runs, and
    when it never said it ran (a store no courier carries yet, or one older than this)."""
    at = courier_ran_at(store)
    if at is None:
        return ""
    late = now - at
    if late <= COURIER_LATE:
        return ""
    minutes = max(1, round(late.total_seconds() / 60))
    return (
        f"; the courier last ran at {at.astimezone(timezone.utc):%H:%M} UTC, {minutes} min "
        "ago: its machine may be asleep or offline"
    )


def status(intent: str, *, store: str | Path, now: datetime | None = None) -> dict:
    """What became of one intent: ``{"id", "status", "answer"}``, a fixed shape, plus
    ``delivery`` and ``as`` once the courier delivered it (below).

    ``status`` is one of :data:`STATUSES`, ``unknown``, or ``missing`` (no such document);
    ``answer`` is one sanitised line, the courier's or a session's answer when there is
    one, else :data:`WAITING`'s line for the status. A message the courier has not
    settled (queued, or held) also says when the courier last ran, once that is more
    than :data:`COURIER_LATE` ago (#561): nothing moves while it does not run.

    Once the courier has delivered it, two more keys say how (the canary reads them):
    ``delivery``, ``delivered`` (to its session) or ``watcher`` (to the watching session),
    and ``as``, the note it went under (:data:`crowsnest.switchboard.NOTE_KINDS`: ``owner``
    is taken as the owner's words, ``connector`` is weighed and confirmed: a second yes).
    Each only when the message was handed or answered and the document holds one of those
    words. The courier writes them; whoever else can write the store could too, so they
    say what happened, never who may act.
    """
    if not DOC_ID.match(intent):
        raise ValueError(f"{intent!r} is not an intent id")
    doc = _read(_intents(store) / f"{intent}.json")
    if doc is None:
        return {"id": intent, "status": MISSING, "answer": WAITING[MISSING]}
    state = doc.get("status", "queued")
    state = state if state in STATUSES else UNKNOWN
    said = doc.get("answer")
    line = (
        publishable_line(_printable(said), limit=ANSWER_LIMIT)
        if isinstance(said, str)
        else ""
    )
    line = line or WAITING[state]
    if state == "queued" or (state == "handed" and doc.get("delivery") == PENDING):
        line += _courier_note(store, now or datetime.now(timezone.utc))
    out = {"id": intent, "status": state, "answer": line}
    if state in ("handed", "done") and doc.get("delivery") in _DELIVERED_BY:
        out["delivery"] = doc["delivery"]
        if doc.get("delivered_as") in _NOTE_WORDS:
            out["as"] = doc["delivered_as"]
    return out


#: How a delivered message went, as :func:`status` shows it: to its session or to the
#: watching session (the courier's ``POSTED`` and ``WATCHER``), and the note's words.
_DELIVERED_BY = ("delivered", "watcher")
_NOTE_WORDS = ("owner", "yes", "approved", "console", "connector", "far", "marked")


def show(intent: str, *, store: str | Path) -> dict | None:
    """One intent whole: ``{"id", "kind", "session", "home", "source", "asked_at", "text",
    "status", "answer"}``, or ``None`` when ``store`` has no such document.

    ``text`` is every line of it, without control characters; every other value is one
    short line. ``status`` and ``answer`` are :func:`status`'s, and ``source`` is ``""``
    when the document names no valid one, as ``asked_at`` is. For a session that was handed
    the intent as one clipped line (``crowsnest watch``, #830); :func:`status` never says
    the text.
    """
    if not DOC_ID.fullmatch(intent):
        raise ValueError(f"{intent!r} is not an intent id")
    doc = _read(_intents(store) / f"{intent}.json")
    if doc is None:
        return None
    said = status(intent, store=store)

    def line(value: object) -> str:
        return " ".join(_shown(str(value or "")).split())[:NAME_LIMIT]

    lines = str(doc.get("text") or "").splitlines()
    return {
        "id": intent,
        "kind": doc["kind"] if doc.get("kind") in (*KINDS, ACTION) else "intent",
        **{k: line(doc.get(k)) for k in ("session", "home")},
        "source": source_of(doc),
        "asked_at": asked if _is_a_time(asked := line(doc.get("at"))) else "",
        "text": "\n".join(_shown(line).rstrip() for line in lines),
        "status": said["status"],
        "answer": said["answer"],
    }


#: The fixed shape of one held intent, as :func:`held` lists it (#137).
HELD_FIELDS = (
    "id",
    "short",
    "kind",
    "session",
    "home",
    "text",
    "source",
    "asked_at",
    "expires_at",
    "link",
    "action",
)


def short_id(intent: str) -> str:
    """The few characters of an intent's id a person can say or type: the start of its
    random tail (ids begin with a time, which many share).

    >>> short_id("20261205T111400Z-3f9a1c2e"), short_id("key-a6ee0a8f"), short_id("plain")
    ('3f9a', 'a6ee', 'plai')
    """
    return str(intent).rsplit("-", 1)[-1][:4]


def page_base(page: str) -> str:
    """``page`` (the address people open) ready to take a fragment: whatever follows a
    ``#`` dropped, and a path that ends in ``/``; ``""`` when no page is named.

    >>> page_base("https://x/crowsnest"), page_base("https://x/crowsnest/#approvals")
    ('https://x/crowsnest/', 'https://x/crowsnest/')
    >>> page_base("https://x/crowsnest/?host=a#lens=map"), page_base("  ")
    ('https://x/crowsnest/?host=a', '')
    """
    base = str(page or "").strip().split("#", 1)[0]
    if not base:
        return ""
    return base if "?" in base or base.endswith("/") else base + "/"


def approval_link(page: str, intent: str) -> str:
    """The address of one approval: ``page`` (the page people open) followed by
    ``#approvals/<intent id>``, which that page lands on; ``""`` when no page is named.

    >>> approval_link("https://x/crowsnest/", "key-1")
    'https://x/crowsnest/#approvals/key-1'
    >>> approval_link("https://x/crowsnest/#approvals", "key-1"), approval_link("", "key-1")
    ('https://x/crowsnest/#approvals/key-1', '')
    """
    base = page_base(page)
    return f"{base}#approvals/{intent}" if base else ""


def held(*, store: str | Path, page: str = "") -> list[dict]:
    """The intents waiting for the owner's tap on the page, oldest first (#137).

    Each is ``{id, short, kind, session, home, text, source, asked_at, expires_at,
    link, action}`` (:data:`HELD_FIELDS`; ``action`` is a held action's name, ``""`` for
    a message), the text exactly as it will be delivered, stripped of
    control characters only. ``short`` is what a person can say of the id
    (:func:`short_id`); ``link`` is that approval's address on ``page`` (the page people
    open, as ``[courier] approve_url`` names it; :func:`approval_link`), so whoever lists
    them can hand the link over without composing it, and ``""`` without a page. What the owner then does (Approve or Decline on the page) shows in
    :func:`status`: ``handed`` with ``waiting for approval``, then ``handed`` with
    ``delivered to ...`` or ``failed`` with ``declined`` / ``not approved in time``. An
    intent past its ``expires_at`` is listed until the courier next ticks and settles it.
    """
    return [
        {key: row[key] for key in HELD_FIELDS}
        for row in approvals(store=store, page=page)
        if row["state"] == "pending" and row["delivery"] == "approval"
    ]


def queued(*, store: str | Path, source: str | None = None) -> list[dict]:
    """The messages waiting behind their source's hourly or burst limit, oldest first
    (#435): what :func:`held` is for the ones waiting for a tap, so a sender that lost an
    id can find it and :func:`withdraw` it.

    Each is ``{id, short, kind, session, source, asked_at, answer}`` (``answer`` is the
    courier's status line, which says its place in the queue). ``source`` limits the list
    to one source, as :func:`withdraw` does. A document counts when it is still
    ``queued`` and its answer starts with :data:`QUEUE_MARK`; the text is left out, since
    whoever withdraws needs the id and the place, not the words.
    """
    out = []
    for path in sorted(_intents(store).glob("*.json")):
        doc = _read(path)
        if (
            not doc
            or doc.get("status", "queued") != "queued"
            or doc.get("kind") not in KINDS
        ):
            continue
        said = str(doc.get("answer") or "")
        if not said.startswith(QUEUE_MARK):
            continue
        if source is not None and source_of(doc) != source:
            continue
        out.append(
            {
                "id": path.stem,
                "short": short_id(path.stem),
                "kind": str(doc.get("kind") or ""),
                "session": _printable(str(doc.get("session") or "")),
                "source": source_of(doc),
                "asked_at": str(doc.get("at") or ""),
                "answer": _printable(said),
            }
        )
    return sorted(out, key=lambda r: (r["asked_at"], r["id"]))


def approvals(*, store: str | Path, page: str = "") -> list[dict]:
    """Every intent that has an approval record, waiting or settled, oldest first.

    Each is a :func:`held` row (:data:`HELD_FIELDS`) plus ``state`` (``pending``,
    ``approved``, ``declined``, ``expired``, ``withdrawn``…), ``delivery`` (what the
    courier last made of it), ``decided_at`` (``""`` while it waits) and ``at`` (when
    the intent was queued, for one that was settled before it was ever asked about). :func:`held` is
    the ones still waiting; this is for whoever must find one after it was settled, such
    as a search that should lead to what became of it.
    """
    folder = _intents(store)
    out = []
    for path in sorted(folder.glob("*.json")):
        doc = _read(path)
        approval = doc.get("approval") if doc else None
        if not doc or not isinstance(approval, dict):
            continue
        out.append(
            {
                "id": path.stem,
                "short": short_id(path.stem),
                "kind": str(doc.get("kind") or ""),
                "session": _printable(str(doc.get("session") or "")),
                "home": _printable(str(doc.get("home") or "")),
                "text": _printable(str(doc.get("text") or "")),
                "source": source_of(doc),
                "asked_at": str(approval.get("asked_at") or ""),
                "expires_at": str(approval.get("expires_at") or ""),
                "link": approval_link(page, path.stem),
                "action": _action_name(doc),
                "at": str(doc.get("at") or ""),
                "state": str(approval.get("state") or ""),
                "delivery": str(doc.get("delivery") or ""),
                "decided_at": str(approval.get("decided_at") or ""),
            }
        )
    return sorted(out, key=lambda row: (row["asked_at"], row["id"]))


def withdraw(
    intent: str,
    *,
    store: str | Path,
    source: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Queue the withdrawal of a message still waiting; ``{"id", "doc", "reused"}``.

    The courier's next tick settles ``intent`` as ``withdrawn`` (status ``failed``, nothing
    sent), provided it is then still queued or waiting for the owner's tap, and that
    ``source`` is the source that queued it (``None`` is the message's own sender, whose
    source it is given; never ``console``, the page's, #501). Checked here so the
    caller hears why at once, and again by the courier, which alone decides. Withdrawing
    twice reuses the first document (its id is derived from the intent's), whose
    ``status`` then says whether that one was applied.
    """
    if (
        not DOC_ID.match(intent)
        or intent.startswith(f"{WITHDRAW}-")
        or len(intent) > WITHDRAW_ID_ROOM
    ):
        raise ValueError(f"{intent!r} is not an intent id")
    if source is not None and not SOURCE.match(source):
        raise ValueError(
            f"a source is a short lowercase name ([a-z][a-z0-9-]*), not {source!r}"
        )
    if source == CONSOLE_SOURCE:  # the page's own: only the page writes it (#501)
        raise ValueError(
            f"{CONSOLE_SOURCE!r} is the crowsnest page's own source; it is not given here"
        )
    folder = _intents(store, create=True)
    name = f"{WITHDRAW}-{intent}"
    earlier = _read(folder / f"{name}.json")
    if earlier is not None:
        return {"id": name, "doc": earlier, "reused": True}
    target = _read(folder / f"{intent}.json")
    if target is None:
        raise ValueError(f"no intent {intent} in the store")
    if str(target.get("kind") or "") == ACTION:
        raise ValueError(f"{intent} is a held action: only the page withdraws one")
    if str(target.get("kind") or "") not in (*HANDED, LIMIT):
        raise ValueError(f"{intent} is not a message that can be withdrawn")
    if source is not None and source_of(target) != source:
        raise ValueError(
            f"{intent} was not queued by {source}: only its sender can withdraw it"
        )
    if source is None:
        # The command line is not the page: it withdraws as the message's own sender, never
        # as ``console`` (#501). A message that has no source has no sender to be.
        source = source_of(target)
        if source == CONSOLE_SOURCE:
            raise ValueError(
                f"{intent} was sent from the page: it is withdrawn there, not from here"
            )
        if not source:
            raise ValueError(
                f"{intent} has no source, so only the page can withdraw it from here"
            )
    approval = target.get("approval") if isinstance(target.get("approval"), dict) else {}
    waiting = target.get("delivery") == APPROVAL and approval.get("state") == "pending"
    if not (waiting or target.get("status", "queued") == "queued"):
        raise ValueError(
            f"{intent} is no longer waiting ({target.get('status')}): nothing to withdraw"
        )
    moment = datetime.now(timezone.utc) if now is None else now
    doc = {
        "kind": WITHDRAW,
        "of": intent,
        "at": moment.astimezone(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z"),
        "status": "queued",
        "source": source,
    }
    if sum(1 for _ in folder.glob("*.json")) >= MAX_DOCS:
        raise ValueError(f"the store's intents are full ({MAX_DOCS}); nothing was queued")
    try:
        _create(folder / f"{name}.json", json.dumps(doc, ensure_ascii=False))
    except FileExistsError:
        return {"id": name, "doc": _read(folder / f"{name}.json") or doc, "reused": True}
    except OSError as exc:
        raise ValueError(f"could not queue the withdrawal ({exc.strerror})") from None
    return {"id": name, "doc": doc, "reused": False}


def _action_name(doc: dict) -> str:
    """A held action's name, as it can be shown; ``""`` for any other intent.

    >>> _action_name({'kind': 'action', 'action': {'name': 'post'}}), _action_name({})
    ('post', '')
    """
    want = doc.get("action") if doc.get("kind") == ACTION else None
    name = want.get("name") if isinstance(want, dict) else None
    return name if isinstance(name, str) and ACTION_NAME.match(name) else ""


def _printable(text: str) -> str:
    """``text`` without control, format or private-use characters; a control becomes a
    space (:func:`crowsnest.courier.printable`, the one spelling of the rule)."""
    return printable(text)


def _is_a_time(text: str) -> bool:
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _shown(text: str) -> str:
    """:func:`_printable`, also without half characters, which no output can encode."""
    return _printable(text).encode("utf-8", "ignore").decode("utf-8")


def _read(path: Path) -> dict | None:
    """The document at ``path``, or ``None`` when it is absent, unreadable or not an object."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _address(session: str, kind: str) -> tuple[str, str]:
    """``(session, home)`` from ``name`` or ``name@home``, checked as one short line each."""
    session = str(session or "").strip()
    if kind == "refresh":
        if session:
            raise ValueError("a refresh is for the whole page: give no session ('')")
        return "", ""
    if not session:
        raise ValueError(f"a {kind} needs a session")
    name, _, home = session.rpartition("@") if "@" in session else (session, "", "")
    for part in (name, home):
        if len(part) > NAME_LIMIT or _CONTROL.search(part):
            raise ValueError(f"{session!r} is not a session name")
    if not name:
        raise ValueError(f"{session!r} names no session")
    return name, home


def _intents(store: str | Path, *, create: bool = False) -> Path:
    """The store's ``intents`` folder, refusing a store that is not a directory here."""
    from crowsnest.publish import is_remote

    if not str(store or "").strip():
        raise ValueError(
            "no console store: pass --store DIR, or set remote in the config file's "
            "[courier] table"
        )
    if is_remote(str(store)):
        raise ValueError(
            f"{store} is on another machine: run this where the store is, "
            "or pass --store DIR"
        )
    root = Path(store).expanduser()
    if not root.is_dir():
        raise ValueError("no console store there: pass --store DIR")
    folder = root / "intents"
    if create:
        try:
            folder.mkdir(exist_ok=True)
        except OSError as exc:
            raise ValueError(
                f"cannot write the store's intents ({exc.strerror})"
            ) from None
    return folder


def _create(path: Path, body: str) -> None:
    """Write ``body`` to ``path`` whole and only if no file is there (a link, then unlink)."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(body, encoding="utf-8")
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
