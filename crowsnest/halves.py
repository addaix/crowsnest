"""The half-page answer of a question card (#234): the reply itself, or a condensed one.

A card has a one-line gist (:mod:`crowsnest.gists`) and the reply as plain text cut at a
fixed length. In between sits the size a person reads on a phone, about half a page:

- a reply that fits (:data:`HALF_PAGE_CHARS`) is shown as it is, its markdown drawn
  (:mod:`crowsnest.mdlite`); nothing is made;
- a longer one is condensed to at most :data:`MAX_WORDS` words by the local ``claude -p``,
  the runner the gists use, keeping every number, link and code span of the original, and
  shown labelled ``generated`` with the source one tap away;
- with generation off, failed, or refused (it dropped a link, a number or a code span), the
  card shows the first half page of the reply, labelled ``raw``.

**Keyed by the reply, not the session.** The store keeps one document per reply text (a
digest of it), so a reply that reaches two questions is condensed once, and a reply that
changes is condensed again. What the model sees is the reply sanitised with the page's
sanitiser first (:func:`crowsnest.live.publishable`), run on this machine under the person's
own account, with no session kept and hooks quiet. What it returns is stored under the data
directory and nowhere else: a document holds the condensed text, never an id of anything
but its digest.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from datetime import datetime, timezone
from pathlib import Path

__all__ = [
    "HALF_PAGE_CHARS",
    "MAX_WORDS",
    "PROMPT",
    "brief_of",
    "cut",
    "dflt_store",
    "fits",
    "half_of",
    "kept",
    "key_of",
    "lost",
    "refresh",
    "revision_of",
]

#: A reply this long or shorter is shown whole: about half a page on a phone.
HALF_PAGE_CHARS = 1800

#: The longest a condensed reply may be.
MAX_WORDS = 250

#: How much of a reply the model is shown.
REPLY_LIMIT = 8000

#: How many replies one refresh condenses: the rest wait for the next publish.
DFLT_LIMIT = 4

#: How long to wait before asking again about a reply the model failed on, doubling with
#: each failure up to the longest.
RETRY_BASE_SECONDS = 3600
RETRY_MAX_SECONDS = 86400

#: How many calls run at once, and how long one may take (as the gists').
DFLT_WORKERS = 4
DFLT_TIMEOUT = 120

PROMPT = """You condense one reply an AI coding session gave a person, so they can read it on
a phone. Answer with JSON only, no prose, exactly: {"text": "..."}

Rules:
- At most 250 words, in the reply's own voice and order, as markdown (short paragraphs, a
  list when the reply has one).
- Keep EVERY number, every link and every `code span` (command, file name, flag) of the
  reply, exactly as written. Keep names, decisions and what was left for the person to do.
- Drop pleasantries, restatements of the question, and detail the person can open the source
  for. Never add anything the reply does not say. Never say that you condensed it.

The reply, as JSON:
"""

_NAMESPACE = uuid.UUID("3b1d2f64-8a47-4c0e-b6c5-92e1a7d04f13")

_LINK = re.compile(r"https?://[^\s)\]>\"'`]+")
_CODE = re.compile(r"`([^`\n]+)`")
_NUMBER = re.compile(r"(?<![\w.])\d[\d,.:/-]*\d|(?<![\w.])\d(?![\w.])")


def dflt_store(root: str | Path | None = None) -> MutableMapping[str, dict]:
    """One JSON file per reply under ``root`` (default ``<data dir>/questions/halves``)."""
    from crowsnest.actions import _DirStore

    if root is None:
        from crowsnest.paths import data_dir

        root = data_dir() / "questions" / "halves"
    return _DirStore(root)


def revision_of(reply: str) -> str:
    """A digest of the reply: what a condensed text was made from."""
    return hashlib.sha1(str(reply or "").encode("utf-8")).hexdigest()[:16]


def key_of(reply: str) -> str:
    """The store key of a reply: a uuid, so it is a safe file name."""
    return str(uuid.uuid5(_NAMESPACE, revision_of(reply)))


def fits(reply: str) -> bool:
    """Whether the reply is short enough to show whole."""
    return len(str(reply or "")) <= HALF_PAGE_CHARS


def cut(reply: str, *, limit: int = HALF_PAGE_CHARS) -> str:
    """The first half page of ``reply``: whole, if it fits, else cut at the last paragraph,
    line or sentence that keeps at least half of the limit, else at a word.

    >>> cut("a" * 10, limit=20)
    'aaaaaaaaaa'
    >>> cut("Some words here.\\n\\nTwo is longer than the rest of it.", limit=22)
    'Some words here.'
    """
    text = str(reply or "")
    if len(text) <= limit:
        return text
    window = text[:limit]
    for mark in ("\n\n", "\n", ". "):
        stop = window.rfind(mark)
        if stop >= limit // 2:
            return window[: stop + (1 if mark == ". " else 0)].rstrip()
    stop = window.rfind(" ")
    return window[: stop if stop > 0 else limit].rstrip()


def brief_of(reply: str) -> dict:
    """What the model is shown: the reply, sanitised whole and clipped."""
    from crowsnest.live import publishable, withhold_blocks

    lines = [publishable(line) for line in withhold_blocks(reply).splitlines()]
    return {"reply": "\n".join(lines)[:REPLY_LIMIT]}


#: How many distinct numbers a condensed text must keep: more than this cannot all fit in
#: :data:`MAX_WORDS` words, and a rule no reply can meet only sends it to the raw cut.
MAX_NUMBERS = 12

#: The longest a condensed text may be, in characters.
MAX_CHARS = 2 * HALF_PAGE_CHARS


def _pieces(text: str) -> tuple[list[str], list[str], list[str]]:
    """The links, the code spans and the numbers (outside both) of ``text``, in order and
    without repeats."""
    links = list(dict.fromkeys(m.group(0).rstrip(".,;:") for m in _LINK.finditer(text)))
    codes = list(dict.fromkeys(m.group(1) for m in _CODE.finditer(text)))
    bare = _CODE.sub(" ", _LINK.sub(" ", text))
    numbers = list(
        dict.fromkeys(m.group(0).rstrip(".,;:") for m in _NUMBER.finditer(bare))
    )
    return links, codes, numbers


def lost(source: str, text: str) -> list[str]:
    """What the condensed ``text`` dropped of ``source``: its links, its code spans and its
    numbers (the first :data:`MAX_NUMBERS`), each compared as a whole, never as a part of
    something longer.

    >>> lost("Run `make test` (12 tests, https://e.org/x).", "Run `make test`: 12 tests.")
    ['https://e.org/x']
    >>> lost("It took 3 s.", "It was quick.")
    ['3']
    >>> lost("It took 3 s and 2023 runs.", "2023 runs.")
    ['3']
    >>> lost("see https://e.org/x", "see https://e.org/xyz")
    ['https://e.org/x']
    """
    (links, codes, numbers), (kept_links, kept_codes, kept_numbers) = (
        _pieces(source),
        _pieces(text),
    )
    return (
        [x for x in links if x not in kept_links]
        + [x for x in codes if x not in kept_codes]
        + [x for x in numbers[:MAX_NUMBERS] if x not in kept_numbers]
    )


def _words(text: str) -> int:
    return len(str(text or "").split())


def kept(answer: Mapping, source: str) -> str:
    """The model's condensed text when it keeps to the rules, else ``""`` (never trusted):
    a string of at most :data:`MAX_WORDS` words that lost no link, code span or number of
    the (sanitised) source."""
    text = answer.get("text") if isinstance(answer, Mapping) else None
    if not isinstance(text, str) or not text.strip():
        return ""
    if _words(text) > MAX_WORDS or len(text) > MAX_CHARS:
        return ""
    if lost(brief_of(source)["reply"], text):
        return ""
    return text.strip()


def refresh(
    replies: Iterable[str],
    *,
    store: MutableMapping[str, dict] | None = None,
    synthesiser: Callable[[Mapping], Mapping] | None = None,
    limit: int = DFLT_LIMIT,
    workers: int = DFLT_WORKERS,
    now: datetime | None = None,
) -> dict:
    """Condense each reply (newest first, as given) that has no document yet, at most
    ``limit``, ``workers`` at a time. A reply the model fails on is asked again next time;
    one it condensed badly is stored empty, so it falls back to :func:`cut` and is not asked
    again until the reply changes. A failure is stored too, with the moment and a count, and
    asked again after an hour, then two, up to a day. A reply skipped for the run's time
    budget (:class:`~crowsnest.actions.GenerationSkipped`) is neither stored nor counted as
    a failure: it is ``waiting`` and the next run asks it at once (#401). Returns ``{"made", "failed", "current", "waiting"}``.
    """
    store = dflt_store() if store is None else store
    if synthesiser is None:
        from crowsnest.actions import claude_synthesiser

        synthesiser = claude_synthesiser(prompt=PROMPT, timeout=DFLT_TIMEOUT)
    now = datetime.now(timezone.utc) if now is None else now
    todo, current, seen = [], 0, set()
    for reply in replies:
        reply = str(reply or "")
        if fits(reply) or reply in seen:
            continue
        seen.add(reply)
        doc = store.get(key_of(reply)) or {}
        if doc.get("rev") == revision_of(reply) and not _retry_due(doc, now):
            current += 1
            continue
        todo.append(reply)
    from concurrent.futures import ThreadPoolExecutor

    from crowsnest.actions import GenerationSkipped

    skipped = object()

    def ask(reply):
        try:
            return synthesiser(brief_of(reply))
        except GenerationSkipped:  # the run's budget: not the reply's fault (#401)
            return skipped
        except Exception:  # noqa: BLE001 -- a model or CLI failing must not fail the page
            return None

    batch = todo[:limit]
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        answers = list(pool.map(ask, batch))
    made = failed = held = 0
    for reply, answer in zip(batch, answers, strict=True):
        if answer is skipped:
            held += 1  # nothing stored, nothing counted: the next run asks it
            continue
        if answer is None:
            failed += 1
            tries = int((store.get(key_of(reply)) or {}).get("tries") or 0) + 1
            # Not condensed, and not asked again at once: the card shows the raw cut.
            store[key_of(reply)] = {
                "rev": revision_of(reply),
                "text": "",
                "failed_at": now.isoformat(timespec="seconds"),
                "tries": tries,
            }
            continue
        store[key_of(reply)] = {
            "rev": revision_of(reply),
            "text": kept(answer, reply),
            "model": str(answer.get("model") or "")
            if isinstance(answer, Mapping)
            else "",
            "made_at": now.isoformat(timespec="seconds"),
        }
        made += 1
    return {
        "made": made,
        "failed": failed,
        "current": current,
        "waiting": max(0, len(todo) - limit) + held,
    }


def _retry_due(doc: Mapping, now: datetime) -> bool:
    """Whether a document that records a failure is old enough to be asked about again."""
    if not doc.get("failed_at"):
        return False
    try:
        failed = datetime.fromisoformat(str(doc["failed_at"]))
    except ValueError:
        return True
    if failed.tzinfo is None:
        failed = failed.replace(tzinfo=timezone.utc)
    wait = min(
        RETRY_BASE_SECONDS * 2 ** max(0, int(doc.get("tries") or 1) - 1),
        RETRY_MAX_SECONDS,
    )
    return (now - failed).total_seconds() >= wait


def half_of(store: Mapping[str, dict], reply: str) -> dict:
    """The half page of ``reply``: ``{"kind", "text"}``.

    ``kind`` is ``"full"`` (it fits: ``text`` is ``""``, the reply is the text),
    ``"generated"`` (``text`` is the condensed one) or ``"raw"`` (``text`` is its first
    half page).

    >>> half_of({}, "short")
    {'kind': 'full', 'text': ''}
    >>> half_of({}, "word " * 400)["kind"]
    'raw'
    """
    reply = str(reply or "")
    if fits(reply):
        return {"kind": "full", "text": ""}
    doc = store.get(key_of(reply)) or {}
    if doc.get("rev") == revision_of(reply) and doc.get("text"):
        return {"kind": "generated", "text": str(doc["text"])}
    return {"kind": "raw", "text": cut(reply)}
