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

**Cases** (:data:`CASES`): one run can send several messages, each to a different address,
and check where each one landed and under which note (``intent status --json``'s
``delivery`` and ``as``), not only that an answer came back. ``direct`` goes to the canary
session; ``wrong-name`` to a name meant for the lookout that no session has (``crowsnest``);
``gone`` to a name no session has ever had; ``ended`` to the name of a session that ended
(given by the caller); ``unmarked`` to the canary session without the owner's mark: the
control, which must *not* be taken as the owner's words; ``read-back`` to the lookout, with
the owner's yes to one harmless action read back to them (:mod:`crowsnest.readback`), which
must arrive under the yes note. A signed case needs the private key
the connector signs with (:func:`gate_runner`'s ``private``), so it runs where that key
lives, as its owner. Each case counts the **second yeses** it would cost the owner
(:func:`second_yeses`): a hold for a tap, or a delivery under a note that tells the session
to confirm with its human first. A signed case passes only with none; the control only with
one.

>>> got = run_canary('sink', send=lambda s, t: 'i1', status=lambda i: 'done: ' + WORD,
...                  word=WORD, sleep=lambda s: None)
>>> got['ok'], got['stage']
(True, 'done')
"""

from __future__ import annotations

import json
import re
import secrets
import shlex
import subprocess
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from crowsnest.intents import QUEUE_MARK

__all__ = [
    "CASES",
    "STAGES",
    "Case",
    "canary_read_back",
    "canary_text",
    "gate_runner",
    "read_private",
    "run_canary",
    "run_cases",
    "second_yeses",
    "ssh_command",
]

#: The stages a canary can stop at, in the order a message passes them. ``landed``: it was
#: delivered, but to the wrong place or under the wrong note.
STAGES = ("busy", "send", "held", "failed", "delivery", "landed", "answer", "done")


@dataclass(frozen=True)
class Case:
    """One message a canary sends: ``to`` is its address (``{session}``, ``{word}`` and
    ``{ended}`` are filled in), ``lands`` where the courier must put it (``delivered``: its
    own session; ``watcher``: the watching session; ``lookout``: either, as a lookout's
    name is delivered straight to the lookout), ``as_`` the note it must go under,
    ``signed`` whether it carries the owner's mark, ``answer`` whether the run waits for the
    receiving session's word (only where the canary session receives it: a lookout is
    never kept waiting on a canary)."""

    name: str
    to: str
    lands: str
    as_: str
    signed: bool = True
    answer: bool = False
    #: The message carries the owner's yes to a read-back (:mod:`crowsnest.readback`),
    #: as the assistant writes one after reading the action back and hearing yes.
    read_back: bool = False
    #: Other notes it may go under and still pass: a read-back lands under the owner's
    #: note on a courier that does not take it as a yes (``[courier] read_back_yes`` off,
    #: the default), which the canary cannot see from where it runs.
    or_as: tuple[str, ...] = ()


#: The cases, by name, in the order a run sends them.
CASES = {
    c.name: c
    for c in (
        Case("direct", "{session}", "delivered", "owner", answer=True),
        Case("wrong-name", "crowsnest", "lookout", "owner"),
        Case("gone", "canary-gone-{word}", "watcher", "owner"),
        Case("ended", "{ended}", "watcher", "owner"),
        Case("unmarked", "{session}", "watcher", "connector", signed=False),
        Case(
            "read-back", "crowsnest", "lookout", "yes", read_back=True, or_as=("owner",)
        ),
    )
}

#: The second yes each note costs (:func:`second_yeses`): the session is told to weigh the
#: message and confirm with its human first. ``approved`` cost a tap on the page already.
_ASKS_AGAIN = {"connector": 1, "far": 1, "approved": 1}

#: What the connector's ``message_session`` rule pins (``bosun_fleet.mark``): the source
#: the gate puts on the intent, and its kind. A mark must cover the same.
SOURCE, KIND = "claude-ai", "tell"

#: How the gate says it refused a request (``hatchway: refused: ...``), and nothing else
#: that fails: an ssh "Connection refused" is a failed call, tried again.
_GATE_REFUSED = re.compile(r"(?:hatchway: )?refused: ")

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


def canary_read_back(word: str) -> str:
    """The message a ``read-back`` canary sends: :func:`canary_text`, with the owner's yes
    to that one harmless action under :data:`crowsnest.readback.HEADER`.

    >>> from crowsnest.readback import agreed
    >>> agreed(canary_read_back('canary-1'))
    ('1. Reply with the single word canary-1.',)
    """
    from crowsnest.readback import HEADER

    return f"{canary_text(word)}\n\n{HEADER}\n1. Reply with the single word {word}.\n"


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
    case: Case | None = None,
) -> dict:
    """Send one canary message to ``session`` and follow it to its answer.

    ``send(session, text)`` queues the message and returns the intent id;
    ``status(intent)`` returns ``intent status``'s line, ``STATUS: ANSWER``, or its
    ``--json`` object. Returns ``{ok, stage, intent, word, detail}``: ``stage`` is
    ``"done"`` when the session answered with the word, else the first stage in
    :data:`STAGES` that failed.

    With a ``case`` (:data:`CASES`), ``session`` is the address the message is sent to,
    and the record also has ``case``, ``delivery``, ``as`` and ``yeses``
    (:func:`second_yeses`): the run passes when the message landed where and as the case
    says, then, for a case that waits for one, when the answer came.

    >>> lines = iter(['queued: queued', 'handed: waiting for your yes: open the page'])
    >>> run_canary('s', send=lambda s, t: 'i', status=lambda i: next(lines),
    ...            word='w', sleep=lambda s: None)['stage']
    'held'
    >>> landed = json.dumps({'status': 'handed', 'answer': 'handed to cn',
    ...                      'delivery': 'watcher', 'as': 'connector'})
    >>> got = run_canary('crowsnest', send=lambda s, t: 'i', status=lambda i: landed,
    ...                  word='w', sleep=lambda s: None, case=CASES['wrong-name'])
    >>> got['stage'], got['yeses']
    ('landed', 1)
    """
    word = word or f"canary-{secrets.token_hex(4)}"
    out = {"ok": False, "stage": "send", "intent": "", "word": word, "detail": ""}
    if case is not None:
        out = {
            **out,
            "case": case.name,
            "to": session,
            "delivery": "",
            "as": "",
            "yeses": 0,
        }
    try:
        text = (
            canary_read_back(word)
            if case is not None and case.read_back
            else canary_text(word)
        )
        sent = send(session, text).strip()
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
    landed = case is None
    while True:
        try:
            got = _read_status(status(intent))
        except Exception as exc:  # noqa: BLE001 -- a failed read is retried until the deadline
            got = {"status": "unreadable", "answer": _one_line(exc)}
        state, answer = got["status"], got["answer"]
        line = f"{state}: {answer}"
        if state == "failed":
            return {**out, "stage": "failed", "detail": answer}
        if any(mark in answer for mark in _HELD) and state != "done":
            return _with_yeses({**out, "stage": "held", "detail": answer})
        if state == "queued" and QUEUE_MARK in answer:
            return {**out, "stage": "busy", "detail": answer}
        if not landed and state in ("handed", "done") and got.get("delivery"):
            out = _with_yeses(
                {**out, "delivery": got["delivery"], "as": got.get("as", "")}
            )
            if why := _misplaced(case, out["delivery"], out["as"]):
                return {**out, "stage": "landed", "detail": why}
            landed = True
            if not case.answer:
                return {**out, "ok": True, "stage": "done", "detail": answer}
        if not landed and state == "done":
            return {
                **out,
                "stage": "landed",
                "detail": "answered, but intent status said nothing of how it was "
                "delivered (the gate's intent_status rule must allow --json)",
            }
        if landed and state == "done":
            ok = word in answer
            return {
                **out,
                "ok": ok,
                "stage": "done" if ok else "answer",
                "detail": answer,
            }
        if clock() >= deadline:
            stage = "delivery" if state in ("queued", "unreadable") else "answer"
            if not landed and state == "handed":
                stage = "landed"
            return {**out, "stage": stage, "detail": line}
        sleep(every)


def run_cases(
    names: Iterable[str],
    *,
    session: str,
    send: Callable[[str, str], str],
    unsigned: Callable[[str, str], str] | None = None,
    status: Callable[[str], str],
    ended: str = "",
    **kwargs,
) -> list[dict]:
    """Run each case named in ``names`` (:data:`CASES`), in order, and return their records.

    ``send`` sends with the owner's mark, ``unsigned`` without it (the ``unmarked``
    control); ``session`` is the canary session, ``ended`` the name of a session that
    ended, for the ``ended`` case. ``kwargs`` go to :func:`run_canary`. A case that cannot
    run here (no ``unsigned`` sender, no ``ended`` name) raises before anything is sent.

    >>> said = iter([json.dumps({'status': 'handed', 'answer': 'x',
    ...                          'delivery': 'watcher', 'as': 'owner'})])
    >>> [r['ok'] for r in run_cases(['gone'], session='sink', send=lambda s, t: 'i',
    ...  status=lambda i: next(said), sleep=lambda s: None)]
    [True]
    """
    cases = []
    for name in names:
        if name not in CASES:
            raise ValueError(f"no canary case {name!r}: one of {', '.join(CASES)}")
        case = CASES[name]
        if not case.signed and unsigned is None:
            raise ValueError(f"the {name} case needs a sender without the mark")
        if "{ended}" in case.to and not ended:
            raise ValueError(f"the {name} case needs the name of a session that ended")
        cases.append(case)
    out = []
    for case in cases:
        word = kwargs.pop("word", None) or f"canary-{secrets.token_hex(4)}"
        to = case.to.format(session=session, word=word, ended=ended)
        out.append(
            run_canary(
                to,
                send=send if case.signed else unsigned,
                status=status,
                word=word,
                case=case,
                **kwargs,
            )
        )
    return out


def second_yeses(stage: str, as_: str) -> int:
    """How many more yeses the owner would be asked for after this delivery: one for a
    message held for a tap, one for a note that tells the session to confirm with its
    human first; none for one taken as the owner's words.

    >>> second_yeses('held', ''), second_yeses('done', 'owner'), second_yeses('done', 'connector')
    (1, 0, 1)
    """
    return 1 if stage == "held" else _ASKS_AGAIN.get(as_, 0)


def _with_yeses(record: dict) -> dict:
    """``record`` with its ``yeses`` counted, when it is a case's."""
    if "case" not in record:
        return record
    return {**record, "yeses": second_yeses(record["stage"], record.get("as", ""))}


def _misplaced(case: Case, delivery: str, as_: str) -> str:
    """Why a delivery is not the one ``case`` expects; ``""`` when it is.

    >>> _misplaced(CASES['gone'], 'watcher', 'owner')
    ''
    >>> print(_misplaced(CASES['direct'], 'watcher', 'connector'))
    went to the watching session as a connector's request; expected its own session as the owner's words
    """
    places = {"delivered": ("delivered",), "watcher": ("watcher",)}
    wanted = places.get(case.lands, ("delivered", "watcher"))
    if delivery in wanted and (as_ == case.as_ or as_ in case.or_as):
        return ""
    return (
        f"went to {_PLACE.get(delivery, delivery or 'nowhere said')} as "
        f"{_AS.get(as_, as_ or 'no note')}; expected "
        f"{_PLACE.get(case.lands, case.lands)} as {_AS.get(case.as_, case.as_)}"
    )


_PLACE = {
    "delivered": "its own session",
    "watcher": "the watching session",
    "lookout": "the lookout",
}
_AS = {
    "owner": "the owner's words",
    "yes": "the owner's yes to a read-back",
    "connector": "a connector's request",
    "approved": "approved on the page",
    "console": "typed on the console page",
    "far": "carried from another machine",
}


def _read_status(said: str) -> dict:
    """``intent status``'s answer as ``{status, answer, ...}``: its ``--json`` object, or
    its ``STATUS: ANSWER`` line.

    >>> _read_status('done: ok')
    {'status': 'done', 'answer': 'ok'}
    """
    said = said.strip()
    if said.startswith("{"):
        got = json.loads(said)
        if isinstance(got, dict):
            return {
                **{k: str(v) for k, v in got.items() if isinstance(v, str)},
                "status": str(got.get("status") or ""),
                "answer": str(got.get("answer") or ""),
            }
    state, _, answer = said.partition(": ")
    return {"status": state, "answer": answer}


#: How the canary reaches a gate on another host: no prompt, no terminal, and a far end that
#: accepts then stalls dropped in about ten seconds (the options of hatchway's ``pinned_ssh``).
SSH = (
    "ssh",
    "-T",
    "-o",
    "BatchMode=yes",
    "-o",
    "ConnectTimeout=6",
    "-o",
    "ServerAliveInterval=5",
    "-o",
    "ServerAliveCountMax=2",
)


def ssh_command(*, identity: str = "", known_hosts: str = "") -> tuple[str, ...]:
    """:data:`SSH`, with ``identity`` (the only key offered) and ``known_hosts`` (the host's
    key checked strictly against it) when given: what a user with no home of its own, such
    as a connector's, needs to reach its gate.

    >>> ssh_command() == SSH
    True
    >>> ssh_command(identity='/k/id', known_hosts='/k/known')[len(SSH):]
    ('-i', '/k/id', '-o', 'IdentitiesOnly=yes', '-o', 'UserKnownHostsFile=/k/known', '-o', 'StrictHostKeyChecking=yes')
    """
    argv = list(SSH)
    if identity:
        argv += ["-i", identity, "-o", "IdentitiesOnly=yes"]
    if known_hosts:
        argv += [
            "-o",
            f"UserKnownHostsFile={known_hosts}",
            "-o",
            "StrictHostKeyChecking=yes",
        ]
    return tuple(argv)


def gate_runner(
    *,
    host: str = "",
    profile: str,
    agent: str = "canary",
    timeout: float = 60.0,
    private: str = "",
    dest: str = "",
    source: str = SOURCE,
    ssh: Sequence[str] = SSH,
    forced: bool = False,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> tuple[Callable[[str, str], str], Callable[[str], str]]:
    """``(send, status)`` for :func:`run_canary` through ``hatchway gate``: the rule a
    connector's ``message_session`` and ``intent_status`` use, on ``host`` over ssh (empty:
    here), as ``agent`` so the gate's log tells canary calls apart.

    With ``private`` (the key the connector signs with), ``send`` adds the owner's mark the
    way the connector's own process does (``bosun_fleet.mark``): over the message as the
    gate's rule stores it (kind ``tell``, ``source``), for the courier named ``dest``. So a
    signed canary is only as good as the place it runs: where the connector's key is, as
    the key's owner. ``status`` asks for ``--json`` (how the message was delivered), and
    for the plain line from then on when the gate's rule refuses it.

    ``ssh`` is the command that reaches ``host`` (:func:`ssh_command` adds a key and a
    known-hosts file). ``forced``: the key's forced command on ``host`` is the gate itself
    (a connector's key), which reads the request from the ssh command line, so the request
    goes alone; the gate's own ``--agent`` and ``--profile`` then apply, not these, so the
    request is led by hatchway's marker naming ``agent`` as its client (``mark_request``,
    when hatchway is importable here), which the gate logs and which allows nothing more.

    >>> calls = []
    >>> fake = lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0, 'i1\\n', '')
    >>> send, status = gate_runner(host='box', profile='p', run=fake)
    >>> send('sink', 'say ok')
    'i1'
    >>> calls[0][0], calls[0][-2], calls[0][-1].startswith('hatchway gate --agent canary')
    ('ssh', 'box', True)
    >>> '--mark' in calls[0][-1]
    False
    >>> send, _ = gate_runner(host='box', profile='p', forced=True, run=fake)
    >>> _ = send('sink', 'say ok')
    >>> calls[-1][-3:-1], 'crowsnest intent put sink' in calls[-1][-1]
    (['--', 'box'], True)
    """
    plain = []  # set once the gate refused --json

    if forced and not host:
        raise ValueError("a forced gate is reached over ssh: name its host")

    def gate(request: str) -> str:
        argv = ["hatchway", "gate", "--agent", agent, "--profile", profile]
        argv += ["--request", request]
        if forced:  # sshd hands the gate the command line as $SSH_ORIGINAL_COMMAND
            argv = [*ssh, "--", host, _labelled(request, agent)]
        elif host:  # the remote shell splits the line again: quote it as one
            argv = [*ssh, "--", host, shlex.join(argv)]
        try:
            done = run(
                argv,
                capture_output=True,
                text=True,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:  # a failed call, which a poll tries again
            raise RuntimeError(f"the gate did not answer in {timeout:g} s") from None
        if done.returncode:
            raise RuntimeError(_one_line(done.stderr or done.stdout or "gate failed"))
        return done.stdout.strip()

    def send(session: str, text: str) -> str:
        key = f"canary-{secrets.token_hex(8)}"
        marked = []
        if private:
            from crowsnest.intents import mark

            marked = [
                "--mark",
                mark(KIND, session, text, source=source, private=private, dest=dest),
            ]
        return gate(
            shlex.join(
                ["crowsnest", "intent", "put", *marked, session, "--text", text]
                + ["--idempotency-key", key]
            )
        )

    def status(intent: str) -> str:
        if not plain:
            try:
                return gate(
                    shlex.join(["crowsnest", "intent", "status", "--json", intent])
                )
            except RuntimeError as exc:
                if not _GATE_REFUSED.match(str(exc)):
                    raise  # a failed call (ssh too says "refused"): the poll tries again
                plain.append(True)
        return gate(shlex.join(["crowsnest", "intent", "status", intent]))

    return send, status


def _labelled(request: str, client: str) -> str:
    """``request`` led by hatchway's marker naming ``client``, so a forced gate's log tells
    the canary's calls apart; unchanged where hatchway is not installed."""
    try:
        from hatchway.gate import mark_request
    except ImportError:
        return request
    return mark_request(request, client)


def read_private(path: str) -> str:
    """The private key in the file ``path``, refused when it is not a regular file of this
    user's that no one else can read: the canary signs only where the key's owner runs
    it. The file is opened once, without following a link, and checked on what was opened.
    """
    import os
    import stat

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(os.path.expanduser(path), flags)
    try:
        file = os.fdopen(fd, encoding="utf-8")
    except BaseException:
        os.close(fd)
        raise
    with file:
        st = os.fstat(file.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise PermissionError(f"{path} is not a regular file")
        if os.name == "posix":
            if st.st_mode & 0o077:
                raise PermissionError(f"{path} is readable by others: chmod 600 it first")
            if st.st_uid != os.getuid():
                raise PermissionError(f"{path} belongs to another user: run as its owner")
        return file.read().strip()


def _one_line(value: object, *, limit: int = 200) -> str:
    """``value`` as one short line.

    >>> _one_line(RuntimeError('a\\nb'))
    'a b'
    """
    return " ".join(str(value).split())[:limit]
