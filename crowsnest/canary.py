"""The canary: one synthetic message, end to end, through the gate a connector uses.

A connector (claude.ai's, through hatchway) queues a message for a session with
``crowsnest intent put`` behind a confined gate, a courier delivers it, the session answers
with ``crowsnest intent answer``, and the connector reads ``crowsnest intent status``. Each
link has broken on its own at some point, and nothing said so until someone sent a real
message and waited. :func:`run_canary` sends a message carrying a fresh word to a canary
session, through the same gate rule, and reads its status through that gate until the
session answers with the word, or a stage fails:

- ``busy``: the sender's hourly limit is used up (the owner's own messages): the canary
  was refused, or waits in the queue behind that limit (#288) and will be delivered in
  turn; nothing was checked, and that is not a failure of the path;
- ``send``: the gate refused the message, or could not be reached;
- ``held``: the courier held it for a tap (a second gate the sender did not expect);
- ``failed``: the courier refused it, or found no such session;
- ``delivery``: still queued at the deadline (the courier is not running);
- ``answer``: delivered, but no answer, or not the word, by the deadline (the session is
  busy, gone, or not reading).

The connector's own front door (its OAuth and the client's card) is outside the check: a
scheduled job cannot be a person in a chat. Everything from the gate inward is the
connector's path.

>>> got = run_canary('sink', send=lambda s, t: 'i1', status=lambda i: 'done: ' + WORD,
...                  word=WORD, sleep=lambda s: None)
>>> got['ok'], got['stage']
(True, 'done')
"""

from __future__ import annotations

import secrets
import shlex
import subprocess
import time
from collections.abc import Callable

from crowsnest.intents import QUEUE_MARK

__all__ = ["STAGES", "canary_text", "gate_runner", "run_canary"]

#: The stages a canary can stop at, in the order a message passes them.
STAGES = ("busy", "send", "held", "failed", "delivery", "answer", "done")

#: A word only for the doctest above.
WORD = "canary-0000"

#: How long a canary waits for its answer, and how often it asks, in seconds.
DFLT_WAIT, DFLT_EVERY = 300.0, 15.0

#: What a held message's status says (crowsnest's courier, AWAITING_AT), now and in
#: documents written before the place was named Approvals.
_HELD = ("waiting for approval", "waiting for your yes")

#: What ``intent put`` and ``intent status`` say about a message behind the hourly limit
#: (queued in turn, or refused when the queue is full); the older refusal's words too.
_LIMITS = (QUEUE_MARK, "in the last hour")


def canary_text(word: str) -> str:
    """The message a canary sends: a plain request for one word, no work.

    >>> canary_text('canary-1')
    'Canary check of the message path: reply with the single word canary-1 and nothing else; no other work.'
    """
    return (
        "Canary check of the message path: reply with the single word "
        f"{word} and nothing else; no other work."
    )


def run_canary(
    session: str,
    *,
    send: Callable[[str, str], str],
    status: Callable[[str], str],
    word: str | None = None,
    wait: float = DFLT_WAIT,
    every: float = DFLT_EVERY,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Send one canary message to ``session`` and follow it to its answer.

    ``send(session, text)`` queues the message and returns the intent id;
    ``status(intent)`` returns ``intent status``'s line, ``STATUS: ANSWER``. Returns
    ``{ok, stage, intent, word, detail}``: ``stage`` is ``"done"`` when the session
    answered with the word, else the first stage in :data:`STAGES` that failed.

    >>> lines = iter(['queued: queued', 'handed: waiting for your yes: open the page'])
    >>> run_canary('s', send=lambda s, t: 'i', status=lambda i: next(lines),
    ...            word='w', sleep=lambda s: None)['stage']
    'held'
    """
    word = word or f"canary-{secrets.token_hex(4)}"
    out = {"ok": False, "stage": "send", "intent": "", "word": word, "detail": ""}
    try:
        sent = send(session, canary_text(word)).strip()
    except Exception as exc:  # noqa: BLE001 -- any failure to queue is the finding
        detail = _one_line(exc)
        stage = "busy" if any(m in detail for m in _LIMITS) else "send"
        return {**out, "stage": stage, "detail": detail}
    # A second line is a note (held, or waiting behind the limit), never the id: the
    # courier's own status line decides, so a dead courier is never read as busy.
    out["intent"] = intent = sent.partition("\n")[0].strip()
    if not intent:
        return {**out, "detail": "the gate returned no intent id"}
    deadline = clock() + wait
    line = ""
    while True:
        try:
            line = status(intent).strip()
        except Exception as exc:  # noqa: BLE001 -- a failed read is retried until the deadline
            line = f"unreadable: {_one_line(exc)}"
        state, _, answer = line.partition(": ")
        if state == "done":
            ok = word in answer
            return {
                **out,
                "ok": ok,
                "stage": "done" if ok else "answer",
                "detail": answer,
            }
        if state == "failed":
            return {**out, "stage": "failed", "detail": answer}
        if any(mark in answer for mark in _HELD):
            return {**out, "stage": "held", "detail": answer}
        if state == "queued" and QUEUE_MARK in answer:
            return {**out, "stage": "busy", "detail": answer}
        if clock() >= deadline:
            stage = "delivery" if state in ("queued", "unreadable") else "answer"
            return {**out, "stage": stage, "detail": line}
        sleep(every)


def gate_runner(
    *,
    host: str = "",
    profile: str,
    agent: str = "canary",
    timeout: float = 60.0,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> tuple[Callable[[str, str], str], Callable[[str], str]]:
    """``(send, status)`` for :func:`run_canary` through ``hatchway gate``: the rule a
    connector's ``message_session`` and ``intent_status`` use, on ``host`` over ssh (empty:
    here), as ``agent`` so the gate's log tells canary calls apart.

    >>> calls = []
    >>> fake = lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0, 'i1\\n', '')
    >>> send, status = gate_runner(host='box', profile='p', run=fake)
    >>> send('sink', 'say ok')
    'i1'
    >>> calls[0][0], calls[0][-2], calls[0][-1].startswith('hatchway gate --agent canary')
    ('ssh', 'box', True)
    """

    def gate(request: str) -> str:
        argv = ["hatchway", "gate", "--agent", agent, "--profile", profile]
        argv += ["--request", request]
        if host:  # the remote shell splits the line again: quote it as one
            argv = ["ssh", "-o", "BatchMode=yes", host, shlex.join(argv)]
        done = run(argv, capture_output=True, text=True, timeout=timeout)
        if done.returncode:
            raise RuntimeError(_one_line(done.stderr or done.stdout or "gate failed"))
        return done.stdout.strip()

    def send(session: str, text: str) -> str:
        key = f"canary-{int(time.time())}"
        return gate(
            shlex.join(
                ["crowsnest", "intent", "put", session, "--text", text]
                + ["--idempotency-key", key]
            )
        )

    def status(intent: str) -> str:
        return gate(shlex.join(["crowsnest", "intent", "status", intent]))

    return send, status


def _one_line(value: object, *, limit: int = 200) -> str:
    """``value`` as one short line.

    >>> _one_line(RuntimeError('a\\nb'))
    'a b'
    """
    return " ".join(str(value).split())[:limit]
