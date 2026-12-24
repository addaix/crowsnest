"""A session's own "I can be archived" signal, kept by session id (#303).

A session that has finished says so with ``crowsnest archivable "<evidence>"``, run from
inside it. That does two things:

* writes its ledger's ``state`` as ``done — <evidence>``, which triage already reads as
  ``safe_to_close``, so every surface that reads the ledger sees it;
* records a **claim**, ``{session_id, name, ledger, state, at}``, under
  ``data_dir()/claims/``, one JSON file per session id.

The claim exists because the ledger alone cannot carry this signal. A ledger is keyed by
name, so a new session that takes the name inherits its ``state``. Also, its file is
rewritten by the Stop hook every turn, so the file's time says nothing about when
``state`` was written. The claim has its own time and its writer's id. It is withdrawn
without anyone deleting it: the session is prompted after it (its time is older than the
last prompt), or its ledger's ``state`` no longer reads what it claimed.

The claim is the session's word; :func:`crowsnest.guard.archive_state` is the verifier,
which runs the closing checks and keeps a session with unlanded work of its own.

>>> store = {}
>>> doc = record({'session_id': 's1', 'name': 'w'}, ledger='/l/w.md',
...              state='done — PR merged', at='2026-01-01T00:00:00Z', store=store)
>>> sorted(store['s1'])
['at', 'ledger', 'name', 'session_id', 'state']
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Iterator, Mapping, MutableMapping
from datetime import datetime, timezone
from pathlib import Path

from crowsnest.paths import data_dir

__all__ = [
    "ClaimStore",
    "dflt_store",
    "record",
    "recorded_refs",
    "state_for",
    "without_recorded",
]

#: The status word a claim writes into the ledger's ``state`` field.
DONE_WORD = "done"

_ID = re.compile(r"^[A-Za-z0-9_.-]+$")


class ClaimStore(MutableMapping):
    """One JSON file per session id in a folder; a key that is not an id is refused."""

    def __init__(self, folder: str | Path) -> None:
        """Keep the documents in ``folder`` (made on the first write)."""
        self.folder = Path(folder)

    def _path(self, key: str) -> Path:
        if not isinstance(key, str) or not _ID.match(key) or key.startswith("."):
            raise KeyError(key)
        return self.folder / f"{key}.json"

    def __getitem__(self, key: str) -> dict:
        """The claim of session ``key``; ``KeyError`` when absent or unreadable."""
        try:
            return json.loads(self._path(key).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise KeyError(key) from exc

    def __setitem__(self, key: str, value: Mapping) -> None:
        """Write the claim atomically (a temp file, then a rename)."""
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(value), indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def __delitem__(self, key: str) -> None:
        """Remove the claim; ``KeyError`` when there is none."""
        try:
            self._path(key).unlink()
        except OSError as exc:
            raise KeyError(key) from exc

    def __iter__(self) -> Iterator[str]:
        """The session ids that hold a claim, in order."""
        if not self.folder.is_dir():
            return iter(())
        return iter(sorted(p.stem for p in self.folder.glob("*.json")))

    def __len__(self) -> int:
        """How many claims are kept."""
        return sum(1 for _ in self)


def dflt_store() -> ClaimStore:
    """The claims under ``data_dir()/claims/``."""
    return ClaimStore(data_dir() / "claims")


#: A whole reference to a GitHub issue or pull request: its URL or ``owner/repo#N``.
_WHOLE_REF = re.compile(
    r"(?:https://github\.com/)?(?P<owner>[A-Za-z0-9-]+)/(?P<repo>[\w.-]+)"
    r"(?:#|/(?:issues|pull)/)(?P<number>[1-9]\d*)"
)


def recorded_refs(refs: str | Iterable[str] = "") -> tuple[str, ...]:
    """The issues and pull requests in ``refs`` as ``owner/repo#N``, each once.

    ``refs`` is one string (commas or spaces between them) or several. Anything that is
    not a whole reference raises ``ValueError``: "the owner will look" records nothing.

    >>> recorded_refs('o/r#3, https://github.com/o/r/pull/4 o/r#3')
    ('o/r#3', 'o/r#4')
    >>> recorded_refs('#3')
    Traceback (most recent call last):
    ...
    ValueError: '#3' is not a whole issue or PR reference (owner/repo#N, or its URL)
    """
    given = [refs] if isinstance(refs, str) else list(refs)
    found: dict[str, None] = {}
    for item in re.split(r"[\s,]+", " ".join(map(str, given)).strip()):
        if not item:
            continue
        ref = _WHOLE_REF.fullmatch(item)
        if not ref:
            raise ValueError(
                f"{item!r} is not a whole issue or PR reference (owner/repo#N, or its URL)"
            )
        found[f"{ref['owner']}/{ref['repo']}#{ref['number']}"] = None
    return tuple(found)


def state_for(evidence: str = "", recorded: str | Iterable[str] = "") -> str:
    """The ledger ``state`` a claim writes: ``done``, or ``done — <evidence>``, and the
    issues and PRs that hold what remains (:func:`recorded_refs`), in brackets.

    >>> state_for(), state_for('  PR #3 merged  ')
    ('done', 'done — PR #3 merged')
    >>> state_for('PR #3 merged', 'o/r#4')
    'done — PR #3 merged [recorded: o/r#4]'
    """
    evidence = " ".join(str(evidence or "").split())
    refs = recorded_refs(recorded)
    said = [evidence] if evidence else []
    said += [f"[recorded: {', '.join(refs)}]"] if refs else []
    return " — ".join([DONE_WORD, " ".join(said)]) if said else DONE_WORD


#: The references a claim's state records (:func:`state_for`), at its end.
_RECORDED = re.compile(r"\[recorded: (?P<refs>[^\[\]]+)\]\s*$")

#: What a sentence about a recorded reference may not hold: a question, or a second thing.
_MORE = re.compile(r"(?i)[?,;]|\b(?:and|also|then|plus|or|but|before|until|please)\b")

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n")


def without_recorded(text: str, state: str) -> str:
    """``text`` less each paragraph that only names what the claim's ``state`` recorded.

    Every sentence of such a paragraph names a recorded issue or pull request, no other,
    and adds nothing to it. A paragraph with anything more stays whole.

    >>> state = state_for('PR #3 merged', 'o/r#4')
    >>> without_recorded('Merged.\\n\\nThe only thing waiting on you is o/r#4.', state)
    'Merged.'
    >>> without_recorded('Waiting on you for o/r#4. Which name?', state)
    'Waiting on you for o/r#4. Which name?'
    >>> without_recorded('Waiting on you for o/r#5.', state)
    'Waiting on you for o/r#5.'
    """
    found = _RECORDED.search(state or "")
    if not found:
        return text
    recorded = set(recorded_refs(found["refs"]))

    def is_recorded(sentence: str) -> bool:
        named = {
            f"{ref['owner']}/{ref['repo']}#{ref['number']}"
            for ref in _WHOLE_REF.finditer(sentence)
        }
        return bool(named) and named <= recorded and not _MORE.search(sentence)

    def stays(paragraph: str) -> bool:
        sentences = [s for s in _SENTENCE_END.split(paragraph) if s.strip()]
        return not sentences or not all(map(is_recorded, sentences))

    return "\n\n".join(p for p in re.split(r"\n[ \t]*\n", text) if stays(p))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def record(
    session: Mapping,
    *,
    ledger: str | Path,
    state: str,
    at: str = "",
    store: MutableMapping | None = None,
) -> dict:
    """Keep ``session``'s claim (``session_id`` and ``name``) and return it."""
    sid = str(session.get("session_id") or "")
    if not sid:
        raise ValueError("a claim needs the session's id")
    doc = {
        "session_id": sid,
        "name": str(session.get("name") or ""),
        "ledger": str(ledger),
        "state": state,
        "at": at or _now(),
    }
    (dflt_store() if store is None else store)[sid] = doc
    return doc
