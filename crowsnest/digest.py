"""The digest: what the person has to do, one card per ask, as Markdown (#213).

``triage``'s *needs you* group answers "which sessions mention a person". Measured on one
machine, 69 sessions sat there, many writing ``none (...)`` as their open question,
others pointing only at issues since closed, and one ``manual-task`` issue under four or
five sessions: perhaps 30 distinct asks behind 69 rows. The digest regroups the same rows
by what is asked:

1. **Blocked now**: sessions whose live status is ``waiting`` (a prompt is open), each
   with its link or its ``crowsnest open`` line.
2. **One card per open issue or pull request** the asks name, every session waiting on it
   listed under it, its ask quoted once per distinct text.
3. **Asks that name no open issue**, one card per session.
4. **Finished sessions** (when ``finished=`` is given: :func:`crowsnest.guard.finished`)
   and the one command that closes them.
5. **Not actually waiting**, folded: an ask that says it asks for nothing
   (:data:`NO_ASK`), and asks whose every named issue is closed.

The references are read with :func:`crowsnest.links.resolve` (markdown links, URLs,
``owner/repo#N``, a bare ``#N`` against the session's own repository) and their state
from :mod:`crowsnest.refstate`'s store: the digest never fetches. A reference whose state
is unknown counts as open, so nothing is folded away on a guess.

Markdown, so any publisher takes it: ``annals publish``, a document store, a chat.
Seams: ``ref_state=`` (``(url) -> {state, title} | None``), ``resolve=`` (``(text,
context) -> links``).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping

#: An ask that says it asks for nothing (``none``, ``nothing``, ``no longer needs``...).
NO_ASK = re.compile(
    r"^\W*(none|nothing|no longer needs|not a question|n/a|no open questions?)\b",
    re.IGNORECASE,
)

_REF = re.compile(r"^https://github\.com/[^/]+/[^/]+/(issues|pull)/\d+$")


def ask_text(row: Mapping) -> str:
    """What a row asks: its verdict's asks, else its reason, else what it waits for."""
    verdict = row.get("verdict") or {}
    asks = [str(a.get("text") or "").strip() for a in verdict.get("asks") or []]
    asks = [a for a in asks if a]
    return "\n".join(asks) or str(verdict.get("reason") or row.get("waiting_for") or "")


def _dflt_resolve(text: str, context: Mapping) -> list[dict]:
    from crowsnest.links import resolve

    return resolve(text, context=context)


def _dflt_ref_state(url: str) -> dict | None:
    from crowsnest.refstate import state_of

    return state_of(url)


def refs_of(row: Mapping, text: str, *, resolve=_dflt_resolve) -> list[str]:
    """The issue and pull request URLs ``text`` names, in order, once."""
    context = {"repo_url": row.get("repo_url") or ""}
    urls = [link["url"] for link in resolve(text, context)]
    return list(dict.fromkeys(u for u in urls if _REF.match(u)))


def _is_open(state: Mapping | None) -> bool:
    return state is None or str(state.get("state") or "").lower() != "closed"


def asks_of(row: Mapping) -> list[str]:
    """A row's asks, one string each: its verdict's asks, else its reason or wait."""
    verdict = row.get("verdict") or {}
    asks = [str(a.get("text") or "").strip() for a in verdict.get("asks") or []]
    asks = [a for a in asks if a]
    fallback = str(verdict.get("reason") or row.get("waiting_for") or "").strip()
    return asks or ([fallback] if fallback else [])


def _asking(triage: Mapping) -> list[Mapping]:
    """The *needs you* rows that are not blocked on a prompt (those are section 1)."""
    rows = (triage.get("groups") or {}).get("needs_you") or []
    return [r for r in rows if r.get("status") != "waiting"]


def named_repos(triage: Mapping, *, resolve=_dflt_resolve) -> list[str]:
    """Every ``owner/repo`` the asks name, for a refresh of their states before a digest.

    >>> row = {'verdict': {'asks': [{'text': 'see o/r#1 and x/y#2'}]}}
    >>> named_repos({'groups': {'needs_you': [row]}}, resolve=lambda t, c: [
    ...     {'url': 'https://github.com/o/r/issues/1'}, {'url': 'https://github.com/x/y/pull/2'}])
    ['o/r', 'x/y']
    """
    found = set()
    for row in _asking(triage):
        for ask in asks_of(row):
            for url in refs_of(row, ask, resolve=resolve):
                parts = url.split("/")
                found.add(f"{parts[3]}/{parts[4]}")
    return sorted(found)


def lines_of(ask: str) -> list[str]:
    r"""An ask's lines, each one placed on its own (a ledger writes one item per line).

    >>> lines_of('  first o/r#1' + chr(10) * 2 + '- second, none of it' + chr(10))
    ['first o/r#1', '- second, none of it']
    """
    return [line.strip() for line in ask.splitlines() if line.strip()]


def collect(
    triage: Mapping,
    *,
    ref_state: Callable[[str], Mapping | None] = _dflt_ref_state,
    resolve=_dflt_resolve,
) -> dict:
    """``triage``'s rows sorted into the digest's sections (see the module docstring).

    Each line of each ask is placed on its own: on the card of every open issue it
    names, in section 3 when it names none, nowhere when it names only closed ones or
    says it asks for nothing. A row none of whose lines stayed goes to section 5.
    """
    groups = triage.get("groups") or {}
    every = [r for rows in groups.values() for r in rows]
    blocked = [r for r in every if r.get("status") == "waiting"]
    by_ref: dict[str, dict] = {}
    no_ref, not_waiting = [], []
    states: dict[str, Mapping | None] = {}

    def state(url):
        if url not in states:
            states[url] = ref_state(url)
        return states[url]

    for row in _asking(triage):
        leftovers, on_cards, closed = [], False, False
        for line in (x for ask in asks_of(row) for x in lines_of(ask)):
            refs = refs_of(row, line, resolve=resolve)
            open_refs = [u for u in refs if _is_open(state(u))]
            if open_refs:
                on_cards = True
                for url in open_refs:
                    card = by_ref.setdefault(
                        url, {"url": url, "state": state(url), "rows": [], "asks": []}
                    )
                    if row not in card["rows"]:
                        card["rows"].append(row)
                    if line not in card["asks"]:
                        card["asks"].append(line)
            elif refs:
                closed = True
            elif not NO_ASK.match(line):
                leftovers.append(line)
        if leftovers:
            no_ref.append({"row": row, "ask": "\n".join(leftovers)})
        elif not on_cards:
            why = (
                "every issue it names is closed"
                if closed
                else "it says it asks for nothing"
            )
            not_waiting.append({"row": row, "ask": ask_text(row), "why": why})
    cards = sorted(by_ref.values(), key=lambda c: (-len(c["rows"]), c["url"]))
    return {
        "blocked": blocked,
        "by_ref": cards,
        "no_ref": no_ref,
        "not_waiting": not_waiting,
        "rows": len(groups.get("needs_you") or []),
    }


# --------------------------------------------------------------------------------------
# Markdown


def _label(url: str) -> str:
    """``owner/repo#N`` for a GitHub issue or pull URL.

    >>> _label('https://github.com/o/r/pull/7')
    'o/r#7'
    """
    parts = url.split("/")
    return f"{parts[3]}/{parts[4]}#{parts[6]}"


def _who(row: Mapping) -> str:
    label = str(row.get("label") or row.get("name") or row.get("session_id") or "?")
    if row.get("home"):
        label += f"@{row['home']}"
    url = row.get("session_url")
    return f"[{label}]({url})" if url else f"`{label}`"


def _quote(text: str) -> list[str]:
    return [f"> {line}" if line.strip() else ">" for line in text.strip().splitlines()]


def _open_hint(row: Mapping) -> str:
    command = row.get("open_command")
    return f" — `{command}`" if command and not row.get("session_url") else ""


def render(
    found: Mapping,
    *,
    finished: Mapping | None = None,
    made_at: str = "",
    title: str = "What waits for you",
) -> str:
    """The digest as Markdown, one line per paragraph."""
    lines = [f"# {title}", ""]
    n_cards = len(found["by_ref"]) + len(found["no_ref"])
    head = (
        f"**{len(found['blocked'])}** blocked on an open prompt, **{len(found['by_ref'])}** "
        f"open issues and **{len(found['no_ref'])}** other asks, from {found['rows']} "
        f"sessions marked *needs you*"
    )
    if found["not_waiting"]:
        head += (
            f" ({len(found['not_waiting'])} of them are not actually waiting: section 5)"
        )
    lines += [head + (f". Built {made_at}." if made_at else "."), ""]
    if not (found["blocked"] or n_cards or found["not_waiting"] or finished):
        return "\n".join([*lines, "Nothing waits for you.", ""])

    lines += ["## 1. Blocked right now (a prompt is open in the session)", ""]
    for row in found["blocked"]:
        why = str(row.get("waiting_for") or "a prompt")
        lines.append(f"- {_who(row)}: **{why}**{_open_hint(row)}")
    if not found["blocked"]:
        lines.append("Nothing.")
    lines.append("")

    lines += ["## 2. Open issues and pull requests that wait for you", ""]
    for i, card in enumerate(found["by_ref"], 1):
        state = card["state"] or {}
        name = state.get("title") or _label(card["url"])
        unknown = "" if card["state"] else " *(state not cached: may be closed)*"
        lines += [
            f"### 2.{i} [{_label(card['url'])}]({card['url']}): {name}{unknown}",
            "",
        ]
        for ask in card["asks"]:
            lines += [*_quote(ask), ""]
        lines += ["**Waiting on it:** " + ", ".join(_who(r) for r in card["rows"]), ""]
    if not found["by_ref"]:
        lines += ["Nothing.", ""]

    lines += ["## 3. Asks that name no open issue", ""]
    for item in found["no_ref"]:
        lines += [f"### {_who(item['row'])}{_open_hint(item['row'])}", ""]
        lines += [*(_quote(item["ask"]) or ["(no text)"]), ""]
    if not found["no_ref"]:
        lines += ["Nothing.", ""]

    if finished is not None:
        lines += ["## 4. Finished sessions that can close", ""]
        ids = finished.get("finished") or []
        if finished.get("command"):
            lines += [f"{len(ids)} finished, by the reaper's own checks:", ""]
            lines += ["```bash", finished["command"], "```", ""]
        if finished.get("archive_command"):
            lines += ["Said they can be archived:", ""]
            lines += ["```bash", finished["archive_command"], "```", ""]
        if not (finished.get("command") or finished.get("archive_command")):
            lines += ["Nothing.", ""]

    if found["not_waiting"]:
        lines += [
            "## 5. Not actually waiting",
            "",
            (
                "<details><summary>"
                f"{len(found['not_waiting'])} sessions triage counted, which ask for nothing"
                "</summary>"
            ),
            "",
        ]
        for item in found["not_waiting"]:
            first = (item["ask"].strip().splitlines() or [""])[0]
            lines.append(f"- {_who(item['row'])}: {item['why']}. *{first[:160]}*")
        lines += ["", "</details>", ""]
    return "\n".join(lines)


def digest(
    triage: Mapping,
    *,
    finished: Mapping | None = None,
    ref_state: Callable[[str], Mapping | None] = _dflt_ref_state,
    resolve=_dflt_resolve,
    title: str = "What waits for you",
) -> str:
    """:func:`collect` then :func:`render`: the whole digest from a ``triage`` result."""
    found = collect(triage, ref_state=ref_state, resolve=resolve)
    return render(
        found, finished=finished, made_at=str(triage.get("made_at") or ""), title=title
    )
