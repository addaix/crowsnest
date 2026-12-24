"""The digest: what the person has to do, one card per ask, as Markdown (#213).

``triage``'s *needs you* group answers "which sessions mention a person". Measured on one
machine, 69 sessions sat there, many writing ``none (...)`` as their open question,
others pointing only at issues since closed, and one ``manual-task`` issue under four or
five sessions: perhaps 30 distinct asks behind 69 rows. The digest regroups the same rows
by what is asked:

1. **Blocked now**: sessions whose live status is ``waiting`` (a prompt is open), from
   every triage group, each with its link or its ``crowsnest open`` line.
2. **One card per open issue or pull request** the asks name, every session waiting on
   it listed under it, each line that names it quoted once.
3. **Asks that name no open issue**, one card per session.
4. **Finished sessions** (when ``finished=`` is given: :func:`crowsnest.guard.finished`)
   and the one command that closes them.
5. **Not actually waiting**, folded: a session all of whose lines say they ask for
   nothing (:func:`asks_nothing`, the whole line) or name only closed or merged issues.

Each *line* of an ask is placed on its own, because a ledger writes one item per line.
The references are read with :func:`crowsnest.links.resolve` (markdown links, URLs,
``owner/repo#N``, a bare ``#N`` against the session's own repository), one card per
:func:`crowsnest.links.identity` (``/issues/5`` and ``/pull/5`` are one), and their state
from :mod:`crowsnest.refstate`'s store: the digest never fetches. A reference whose state
is unknown counts as open and says so, so nothing is folded away on a guess.

Every string from a ledger, a transcript or an issue title goes through the page's own
:class:`crowsnest.egress.Sanitizer` (credentials withheld, home paths shortened, HTML
escaped), and a markdown link to anything but ``http(s)`` is defused: the digest is made
to be published.

Seams: ``ref_state=`` (``(url) -> {state, title} | None``), ``resolve=`` (``(text,
context) -> links``).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping

#: A line that asks for nothing: one of these words, then nothing or only a reason
#: (``none (all landed)``, ``Nothing.``, ``n/a: done``). Never a line that goes on to ask
#: (``nothing works without your token``): hiding a real ask is the expensive error. The
#: reason (``rest``) is judged by :func:`asks_nothing`.
NO_ASK = re.compile(
    r"^\W*(none|nothing|no longer needs (you|anything)|not a question|n/a"
    r"|no open questions?|no manual[- ]task( needed)?)\s*(?P<rest>[.:;,(—-].*)?$",
    re.IGNORECASE,
)

#: A reason longer than this many words is read as an ask, unless it is in brackets.
REASON_WORDS = 6

#: How much of an ask that is not waiting any more the digest quotes.
NOT_WAITING_SHOWN = 160

#: Words that make a reason a request: a person addressed, a need, a remainder, a
#: question, or a verb that starts an order (``Nothing: send me the token``,
#: ``None. Pay the invoice.``, ``none; should I squash``).
_ASKING = re.compile(
    r"(?i)\?|\b(you|your|please|need|needs|must|but|except|until|still|yet|can|could"
    r"|should|would|may|i|we|me|my|us|our)\b|^\W*(send|give|run|pay|approve|rotate|delete|merge"
    r"|attach|review|decide|check|confirm|sign|install|push|close|restart|set|add|remove"
    r"|buy|renew|reply|answer|read|open|look|tell|let|make|do)\b"
)


#: Every word of a "nothing" reason must be one of these (or a number): a name, a verb
#: nobody listed or any other word means there is something in it to read (#422).
_QUIET = frozenset(
    [
        "a",
        "an",
        "the",
        "all",
        "and",
        "or",
        "but",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "has",
        "have",
        "had",
        "it",
        "its",
        "this",
        "that",
        "to",
        "of",
        "on",
        "in",
        "for",
        "with",
        "by",
        "at",
        "as",
        "no",
        "not",
        "nothing",
        "none",
        "left",
        "more",
        "else",
        "further",
        "other",
        "pr",
        "prs",
        "pull",
        "request",
        "requests",
        "issue",
        "issues",
        "ci",
        "tests",
        "checks",
        "builds",
        "branch",
        "branches",
        "work",
        "worktree",
        "worktrees",
        "change",
        "changes",
        "released",
        "main",
        "done",
        "landed",
        "merged",
        "closed",
        "complete",
        "completed",
        "finished",
        "resolved",
        "shipped",
        "green",
        "passing",
        "passes",
        "passed",
        "fine",
        "ok",
        "okay",
        "set",
        "up",
        "date",
        "current",
        "clean",
        "ready",
        "waiting",
        "working",
        "progress",
        "pending",
        "queued",
        "flight",
        "running",
        "now",
        "yet",
        "again",
        "here",
        "there",
        "so",
        "far",
        "lander",
        "cadence",
        "runs",
        "deployed",
    ]
)


def _only_quiet_words(reason: str) -> bool:
    words = re.findall(r"[a-z']+|\d+", reason.lower())
    return bool(words) and all(w in _QUIET or w.isdigit() for w in words)


def asks_nothing(line: str) -> bool:
    """Whether ``line`` asks for nothing: a :data:`NO_ASK` word, then nothing, a reason in
    brackets, or a short reason that neither addresses the person nor orders anything.

    >>> [asks_nothing(t) for t in ('none (all landed)', 'Nothing.', 'n/a: done')]
    [True, True, True]
    >>> [asks_nothing(t) for t in ('Nothing: send me the token', 'None. Pay the invoice.',
    ...                            'none; should I squash?', 'nothing works without you')]
    [False, False, False, False]
    >>> [asks_nothing(t) for t in ("N/A - Grant me access", "None. Deploy prod.",
    ...                            "Nothing: token pls", "none: ship it")]
    [False, False, False, False]
    """
    found = NO_ASK.match(line)
    if not found:
        return False
    rest = (found.group("rest") or "").strip()
    reason = rest.lstrip(".:;,—- ").strip()
    if rest.startswith("(") and rest.rstrip(".").endswith(")"):
        reason = rest.rstrip(".")[1:-1]
        return _only_quiet_words(reason) and not _ASKING.search(reason)
    return not reason or (
        len(reason.split()) <= REASON_WORDS
        and _only_quiet_words(reason)
        and not _ASKING.search(reason)
    )


#: Issue states that mean done.
DONE = frozenset({"closed", "merged"})

#: How many references one line may put on cards (``links.resolve`` caps at 12 itself).
MAX_REFS_PER_LINE = 200

_UNSAFE_LINK = re.compile(r"\]\(\s*(?!https?://)")

#: A reference-style link definition (``[g]: javascript:...``): renderers that honour it
#: make every ``[text][g]`` an ``href`` to whatever it says. Defused unless http(s) (#404).
_UNSAFE_DEFINITION = re.compile(
    r"(?m)^([ \t>*+\-\d.)]*)(\[?[^\n\]\\]*(?:\\.[^\n\]\\]*)*)\]:(?![ \t]*https?://)"
)


def asks_of(row: Mapping) -> list[str]:
    """A row's asks, one string each: its verdict's asks, else its reason or wait."""
    verdict = row.get("verdict") or {}
    asks = [str(a.get("text") or "").strip() for a in verdict.get("asks") or []]
    asks = [a for a in asks if a]
    fallback = str(verdict.get("reason") or row.get("waiting_for") or "").strip()
    return asks or ([fallback] if fallback else [])


def ask_text(row: Mapping) -> str:
    """What a row asks, as one text."""
    return "\n".join(asks_of(row))


def lines_of(ask: str) -> list[str]:
    """An ask's lines, each one placed on its own (a ledger writes one item per line).

    >>> lines_of('  first o/r#1' + chr(10) * 2 + '- second, none of it' + chr(10))
    ['first o/r#1', '- second, none of it']
    """
    return [line.strip() for line in ask.splitlines() if line.strip()]


def _dflt_resolve(text: str, context: Mapping) -> list[dict]:
    from crowsnest.links import resolve

    return resolve(text, context=context, limit=MAX_REFS_PER_LINE)


def _dflt_ref_state(url: str) -> dict | None:
    from crowsnest.refstate import state_of

    return state_of(url)


def canonical(url: str) -> str:
    """An issue or pull request URL with any fragment or sub-page cut; ``""`` for
    anything else.

    >>> canonical('https://github.com/o/r/issues/5#issuecomment-1')
    'https://github.com/o/r/issues/5'
    >>> canonical('https://github.com/o/r/pull/5/files')
    'https://github.com/o/r/pull/5'
    >>> canonical('https://github.com/o/r/commit/abc1234')
    ''
    """
    from crowsnest.links import github_ref

    kind, owner, repo, number = github_ref(str(url).split("#", 1)[0])
    if kind not in ("issue", "pr") or not number:
        return ""
    page = "pull" if kind == "pr" else "issues"
    return f"https://github.com/{owner}/{repo}/{page}/{number}"


def refs_of(row: Mapping, text: str, *, resolve=_dflt_resolve) -> list[str]:
    """The issue and pull request URLs ``text`` names, once each."""
    context = {"repo_url": row.get("repo_url") or ""}
    urls = (canonical(link["url"]) for link in resolve(text, context))
    return list(dict.fromkeys(u for u in urls if u))


def _identity(url: str) -> str:
    from crowsnest.links import identity

    return identity(url).lower()


def _is_open(state: Mapping | None) -> bool:
    return state is None or str(state.get("state") or "").lower() not in DONE


def _key(row: Mapping) -> tuple:
    return (row.get("session_id") or row.get("label"), row.get("home") or "")


def named_repos(triage: Mapping, *, resolve=_dflt_resolve) -> list[str]:
    """Every ``owner/repo`` the asks name, for a refresh of their states before a digest.

    >>> row = {'verdict': {'asks': [{'text': 'see o/r#1 and x/y#2'}]}}
    >>> named_repos({'groups': {'needs_you': [row]}}, resolve=lambda t, c: [
    ...     {'url': 'https://github.com/o/r/issues/1'}, {'url': 'https://github.com/x/y/pull/2'}])
    ['o/r', 'x/y']
    """
    found = set()
    for row in (triage.get("groups") or {}).get("needs_you") or []:
        for ask in asks_of(row):
            for url in refs_of(row, ask, resolve=resolve):
                parts = url.split("/")
                found.add(f"{parts[3]}/{parts[4]}")
    return sorted(found)


def collect(
    triage: Mapping,
    *,
    ref_state: Callable[[str], Mapping | None] = _dflt_ref_state,
    resolve=_dflt_resolve,
) -> dict:
    """``triage``'s rows sorted into the digest's sections (see the module docstring).

    A *needs you* row blocked on a prompt is in section 1 and its asks still go on their
    cards, or, when they name no open issue, in section 3 (#404); any other group's blocked
    row is in section 1 only.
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

    for row in groups.get("needs_you") or []:
        leftovers, on_cards, closed = [], False, False
        for line, said in (x for ask in asks_of(row) for x in _judged_lines(ask)):
            refs = refs_of(row, said, resolve=resolve)
            if line != said.strip():  # withheld: no part of it as a link nobody knows
                refs = [u for u in refs if state(u) is not None]
            open_refs = [u for u in refs if _is_open(state(u))]
            if open_refs:
                on_cards = True
                for url in open_refs:
                    card = by_ref.setdefault(
                        _identity(url),
                        {"url": url, "state": state(url), "rows": [], "asks": []},
                    )
                    if card["state"] is None and state(url) is not None:
                        card["state"] = state(url)
                    if _key(row) not in {_key(r) for r in card["rows"]}:
                        card["rows"].append(row)
                    if line not in card["asks"]:
                        card["asks"].append(line)
            elif refs:
                closed = True
            elif not asks_nothing(line):
                leftovers.append(line)
        if row.get("status") == "waiting":
            # section 1 says what it waits for; its cards carry the rest, and an ask that
            # names no issue is not lost because the row is blocked
            if leftovers:
                no_ref.append({"row": row, "ask": "\n".join(leftovers)})
            continue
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


def clean(text) -> str:
    """One string, safe to publish in Markdown: the page's sanitiser, then any link to
    something other than ``http(s)`` defused.

    >>> clean('a "q" <b> [x](javascript:alert(1)) [y](https://e.org)')
    'a "q" &lt;b&gt; [x]\\\\(javascript:alert(1)) [y](https://e.org)'
    """
    from crowsnest.egress import Sanitizer

    # Quotes are safe in Markdown and its HTML; only `<`, `>` and `&` stay escaped.
    safe = Sanitizer().text(text).replace("&quot;", '"').replace("&#x27;", "'")
    safe = _UNSAFE_DEFINITION.sub(r"\1\2\\]:", safe)
    # no image either: its address would be loaded by whoever opens the digest (#404)
    return _UNSAFE_LINK.sub(r"]\\(", safe).replace("![", "!\\[")


def _label(url: str) -> str:
    """``owner/repo#N`` for a GitHub issue or pull URL.

    >>> _label('https://github.com/o/r/pull/7')
    'o/r#7'
    """
    parts = url.split("/")
    return f"{parts[3]}/{parts[4]}#{parts[6]}"


def _code(text: str) -> str:
    """``text`` as a code span, fenced longer than any backtick run inside it.

    >>> _code('a`b')
    '``a`b``'
    """
    fence = "`" * (max((len(m) for m in re.findall(r"`+", text)), default=0) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _who(row: Mapping) -> str:
    label = str(row.get("label") or row.get("name") or row.get("session_id") or "?")
    if row.get("home"):
        label += f"@{row['home']}"
    label = clean(label)
    url = str(row.get("session_url") or "")
    if url.startswith("https://") and not set(url) & set("()<> "):
        return "[" + label.replace("[", "(").replace("]", ")") + f"]({url})"
    return _code(label)


def _judged_lines(ask: str) -> list[tuple[str, str]]:
    """Each of an ask's lines as it may be shown, judged while they are together, and as
    it was said: what it names is read there."""
    from crowsnest.live import withhold_blocks, withhold_lines

    said = withhold_blocks(ask).splitlines()
    shown = withhold_lines(ask).splitlines()
    if len(shown) != len(said):
        said = shown
    return [(a.strip(), b) for a, b in zip(shown, said) if a.strip()]


def _quote(text: str) -> list[str]:
    from crowsnest.live import squeezed_note, withhold_lines

    lines = withhold_lines(text.strip()).splitlines()
    return [f"> {squeezed_note(x) or clean(x)}" for x in lines if x.strip()]


def _open_hint(row: Mapping) -> str:
    command = row.get("open_command")
    if not command or row.get("session_url"):
        return ""
    return " — " + _code(clean(command))


def _fenced(text: str, lang: str = "") -> list[str]:
    """``text`` in a code block fenced longer than any backtick run inside it.

    >>> _fenced('a ``` b', 'bash')
    ['````bash', 'a ``` b', '````']
    """
    fence = "`" * max(3, max((len(m) for m in re.findall(r"`+", text)), default=0) + 1)
    return [fence + lang, *text.splitlines(), fence]


def _synthesis(made: Mapping | None) -> list[str]:
    """A card's synthesised lines (:mod:`crowsnest.cards`), or nothing."""
    from crowsnest.live import publishable

    if not made:
        return []
    out = []
    if made.get("what"):
        stale = (
            " *(the issue says this may already be done)*" if made.get("stale") else ""
        )
        out += [f"**Do:** {clean(made['what'])}{stale}", ""]
    if made.get("recommendation"):
        out += [f"**Recommended:** {clean(made['recommendation'])}", ""]
    if made.get("command"):
        out += [*_fenced(publishable(made["command"]), "bash"), ""]
    if made.get("browser_steps"):
        out += [f"**In the browser:** {clean(made['browser_steps'])}", ""]
    return out


def render(
    found: Mapping,
    *,
    finished: Mapping | None = None,
    made_at: str = "",
    title: str = "What waits for you",
    notes: tuple[str, ...] | list[str] = (),
    card_of: Callable[[str], Mapping | None] | None = None,
) -> str:
    """The digest as Markdown, one line per paragraph.

    ``card_of(url)`` is a card's stored synthesis (:func:`crowsnest.cards.card_for`); when
    given, each issue's card opens with what to do, the recommendation, the command and
    the browser steps it holds. ``None`` (the default) shows the asks alone.
    """
    from crowsnest.live import shown_line

    lines = [f"# {title}", ""]
    n_cards = len(found["by_ref"]) + len(found["no_ref"])
    head = (
        f"**{len(found['blocked'])}** blocked on an open prompt, "
        f"**{len(found['by_ref'])}** open issues and pull requests, and "
        f"**{len(found['no_ref'])}** other asks, from {found['rows']} sessions marked "
        "*needs you*"
    )
    if found["not_waiting"]:
        head += (
            f" ({len(found['not_waiting'])} of them are not actually waiting: section 5)"
        )
    lines += [head + (f". Built {made_at}." if made_at else "."), ""]
    lines += [*(f"*{clean(n)}*" for n in notes), *([""] if notes else [])]
    if not (found["blocked"] or n_cards or found["not_waiting"] or finished):
        return "\n".join([*lines, "Nothing waits for you.", ""])

    lines += ["## 1. Blocked right now (a prompt is open in the session)", ""]
    for row in found["blocked"]:
        why = clean(row.get("waiting_for") or "a prompt")
        lines.append(f"- {_who(row)}: {_code(why)}{_open_hint(row)}")
    if not found["blocked"]:
        lines.append("Nothing.")
    lines.append("")

    lines += ["## 2. Open issues and pull requests that wait for you", ""]
    for i, card in enumerate(found["by_ref"], 1):
        state = card["state"] or {}
        name = clean(state.get("title") or _label(card["url"]))
        unknown = "" if card["state"] else " *(state not cached: may be closed)*"
        lines += [
            f"### 2.{i} [{_label(card['url'])}]({card['url']}): {name}{unknown}",
            "",
        ]
        lines += _synthesis(card_of(card["url"]) if card_of else None)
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
            closable = [i for i in ids if i not in set(finished.get("archivable") or [])]
            lines += [f"{len(closable)} finished, by the reaper's own checks:", ""]
            lines += ["```bash", clean(finished["command"]), "```", ""]
        if finished.get("archive_command"):
            lines += ["Said they can be archived:", ""]
            lines += ["```bash", clean(finished["archive_command"]), "```", ""]
        if not (finished.get("command") or finished.get("archive_command")):
            lines += ["Nothing.", ""]

    if found["not_waiting"]:
        n = len(found["not_waiting"])
        lines += [
            "## 5. Not actually waiting",
            "",
            f"<details><summary>{n} sessions triage counted, which ask for nothing</summary>",
            "",
        ]
        for item in found["not_waiting"]:
            first = next((shown for shown, _ in _judged_lines(item["ask"])), "")
            first = clean(shown_line(first, limit=NOT_WAITING_SHOWN))
            lines.append(f"- {_who(item['row'])}: {item['why']}. *{first}*")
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
