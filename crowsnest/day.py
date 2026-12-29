"""What every session did since a time, on every machine, as data and as Markdown (#186).

``crowsnest digest`` says what the person has to do now; this says what happened: which
sessions wrote in the window, what each shipped, what it left open and what it needs. It
only gathers. The prose (a summary, a spoken overview) is the caller's.

**Sources** are callables ``(window) -> records``, run in order, each in its own ``try``: one
that fails is named in the result and costs nothing else. A record is a dict with a
``kind``: ``session`` (what a ledger says), ``merged`` or ``opened`` (a pull request or an
issue). The defaults read this machine's ledgers and the mirrors other machines push here
(:mod:`crowsnest.ledger_mirror`); :func:`from_github` asks ``gh``, and only when named.

**A ledger's lines carry no date**, so what a session shipped is everything its ledger lists.
A ledger that covers more than the window says so, in the data (``started_before``,
``written_since``) and on the page. And only the last writing of a ledger is dated: for a
window that is over, a session that wrote again since is listed when a time inside its
ledger falls in the window, and is otherwise named as one that may have worked then.

>>> window = Window.of('2026-02-01T00:00:00Z', until='2026-02-02T00:00:00Z')
>>> one = lambda w: [{'kind': 'session', 'name': 'fixer', 'machine': 'm1', 'shipped': ['o/r#1']}]
>>> def broken(w): raise OSError('no route')
>>> got = collect(window, sources={'ledgers': one, 'far': broken})
>>> [s['name'] for s in got['sessions']], got['failed']
(['fixer'], {'far': 'no route'})
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, time, timezone
from pathlib import Path

__all__ = [
    "NEEDS",
    "PARTIAL",
    "SHIPPED",
    "Window",
    "collect",
    "from_github",
    "from_ledgers",
    "from_mirrors",
    "render",
]

#: The ledger lines that say what a session shipped, by their label, each naming what
#: (``closed: owner/repo#4 <url>``); the ones that say what it landed in part; and the ones
#: that say what is left for somebody else.
SHIPPED = ("closed", "noissue")
PARTIAL = ("partial",)
NEEDS = ("needs-deploy", "needs-check")

#: How long before the window's end a mirror's last push may be before the page says so.
MIRROR_LATE_S = 30 * 60

#: Most results one GitHub search returns; a search that reaches it says so.
GH_LIMIT = 200
GH_TIMEOUT_S = 60

#: Longest text of one ledger line on the page (the data has it whole).
LINE_SHOWN = 300


def _says_nothing(line: str) -> bool:
    """Whether a line is empty or a none (``none (all landed)``), by the digest's rule."""
    from crowsnest.digest import asks_nothing

    return not line.strip() or asks_nothing(line)


@dataclass(frozen=True)
class Window:
    """The time a digest covers, ``since`` up to ``until``, both aware. ``to_now``: it was
    given no end, so what is written while it is read is in it too."""

    since: datetime
    until: datetime
    to_now: bool = False

    @classmethod
    def of(cls, since: str = "today", *, until: str = "", now: datetime | None = None):
        """From what a person types: ``today`` (this machine's midnight), a span back
        (``90m``, ``24h``, ``3d``) or an ISO time, on this machine's clock when it names no
        zone. Both ends are kept on this machine's clock.

        >>> now = datetime(2026, 2, 1, 12, tzinfo=timezone.utc)
        >>> Window.of('2h', now=now).since == datetime(2026, 2, 1, 10, tzinfo=timezone.utc)
        True
        """
        now = now or datetime.now(timezone.utc)
        start = _moment(since, now=now)
        if start is None:
            raise ValueError("a digest needs a start: today, 24h, 3d or an ISO time")
        given = _moment(until, now=now)
        end = given or now.astimezone()
        if end <= start:
            raise ValueError(f"the window ends ({end}) before it starts ({start})")
        return cls(start, end, to_now=given is None)

    def holds(self, moment: float) -> bool:
        return self.since.timestamp() <= moment <= self.until.timestamp()


def _moment(typed: str, *, now: datetime) -> datetime | None:
    """A time a person typed, on this machine's clock; ``None`` for none."""
    from crowsnest.eventlog import since_of

    typed = str(typed or "").strip()
    if typed == "today":
        # midnight by the clock on the wall: not now's offset, which may be another one
        # on the day the clocks change
        return datetime.combine(now.astimezone().date(), time()).astimezone()
    try:
        local = datetime.fromisoformat(typed)
        if local.tzinfo is None:
            return local.astimezone()
    except ValueError:
        pass  # a span, a time with a zone, or nothing: since_of's to judge
    moment = since_of(typed, now=now)
    return moment and moment.astimezone()


def _time_in(stamp: str) -> datetime | None:
    """The time a file states, or ``None`` when it states none that can be read."""
    try:
        moment = datetime.fromisoformat(str(stamp).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


Source = Callable[[Window], Iterable[dict]]


def _items(value: str) -> list[str]:
    """A field's entries, bullets and numbers off, the ones that say nothing left out. An
    indented line goes on with the entry above it; any other line is an entry of its own.

    >>> _items('- squash\\n  or rebase?\\n- none')
    ['squash or rebase?']
    >>> _items('1. squash?\\n2) rebase?\\nwhich key?')
    ['squash?', 'rebase?', 'which key?']
    """
    from crowsnest.live import squeezed_note, withhold_blocks, withhold_lines

    written = withhold_blocks(value or "").splitlines()
    judged = withhold_lines(value or "").splitlines()  # while its lines are together
    entries: list[list[tuple[str, str]]] = [[]]
    for line, shown in zip(written, judged):
        # told apart by the line as written: a note in its place has no indent
        bullet = re.match(r"\s*(?:[-*]|\d+[.)])\s+", line)
        if bullet or not line[:1].isspace():
            entries.append([])
        text = line[bullet.end() if bullet else 0 :].strip()
        entries[-1].append((text, text if shown == line else shown.strip()))
    # an entry is one line from here on, so it is judged as one too, before the notes in it
    # hide what the rest of it is
    found = (
        squeezed_note(" ".join(text for text, _ in entry))
        or " ".join(shown for _, shown in entry).strip()
        for entry in entries
    )
    return [x for x in found if not _says_nothing(x)]


def _outside_fences(text: str) -> str:
    """``text`` without its fenced blocks: an example of a line is not a line about work. A
    fence that never closes hides nothing.

    >>> _outside_fences('a\\n~~~\\nb\\n~~~\\nc\\n```\\nd')
    'a\\nc\\n```\\nd'
    """
    kept: list[str] = []
    fence, opened = "", 0
    for line in text.splitlines():
        mark = line.strip()[:3]
        if fence and mark == fence and not line.strip().strip(fence[0]):
            del kept[opened:]
            fence = ""
            continue
        if not fence and mark in ("```", "~~~"):
            fence, opened = mark, len(kept)
        kept.append(line)
    return "\n".join(kept)


#: What a shipped line must name: ``owner/repo#4``, ``#4`` or a URL. "closed: not yet" ships
#: nothing.
_NAMES_WORK = re.compile(r"#\d+\b|https?://\S")
_NOT_DONE = re.compile(
    r"(?:not|none|nope|nothing|never)\b"
    # "no, ...", "no - ...", "no -> ..."; not "No --flag"
    r"|no(?:\s*[,.;:!]|\s*[\u2013\u2014\u2192]|\s*-+>?\s)",
    re.IGNORECASE,
)
#: "no (its reason)". "No (more) hangs" says what a change took away: the word is alone
#: in its brackets, unlike "no (further checks pending)".
_NO_BRACKET = re.compile(
    r"no\s*\((?!\s*(?:more|longer|extra|additional|further|new)\s*\))", re.IGNORECASE
)


def _labelled(text: str, labels: Iterable[str]) -> list[str]:
    """The lines of ``text`` that open with one of ``labels``, each once.

    >>> _labelled('- closed: o/r#4 done\\nneeds-check: none\\nit closed: x', ['closed', 'needs-check'])
    ['closed: o/r#4 done']
    """
    line = re.compile(
        r"^(?:[-*]\s+)?(" + "|".join(map(re.escape, labels)) + r"):[ \t]*(\S.*)$",
        re.MULTILINE,
    )
    found = (
        f"{m[1]}: {m[2].strip()}" for m in line.finditer(text) if not _says_nothing(m[2])
    )
    return list(dict.fromkeys(found))


def _landed(text: str, labels: Iterable[str]) -> list[str]:
    """:func:`_labelled`, only the lines that name what landed.

    >>> _landed('closed: not yet\\nclosed: o/r#4\\nclosed: no, o/r#5 is open', ['closed'])
    ['closed: o/r#4']
    """
    lines = ((x, x.partition(": ")[2]) for x in _labelled(text, labels))
    return [
        x
        for x, says in lines
        if _NAMES_WORK.search(says)
        and not _NOT_DONE.match(says)
        and not _NO_BRACKET.match(says)
    ]


def _session(page: Mapping, *, machine: str, window: Window) -> dict | None:
    """One ledger last written in ``window`` or since, as a ``session`` record; as an
    ``unsure`` one when only what it did since is dated; ``None`` when it began since."""
    from crowsnest.ledger import session_entries, split_stamp, state_stamp

    fields, text = page["fields"], _outside_fences(page["text"])
    said_at, last_said = split_stamp(fields["last_said"])
    asked_at, _ = split_stamp(fields["last_asked"])
    begun = [_time_in(e["first_seen"]) for e in session_entries(fields["sessions"])]
    begun = sorted(t for t in begun if t is not None)
    listed = [x for x in fields["sessions"].splitlines() if x.strip()]
    all_dated = 0 < len(listed) == len(begun)
    since = not window.to_now and page["updated_at"] > window.until.timestamp()
    if since:
        if all_dated and begun[0] > window.until:
            return None
        told = [*begun, *map(_time_in, (state_stamp(fields), said_at, asked_at))]
        if not any(t is not None and window.holds(t.timestamp()) for t in told):
            return {"kind": "unsure", "machine": machine, "name": page["name"]}
    before = bool(begun) and begun[0] < window.since
    return {
        "kind": "session",
        "name": page["name"],
        "machine": machine,
        "at": datetime.fromtimestamp(page["updated_at"], timezone.utc).isoformat(
            timespec="seconds"
        ),
        "state": fields["state"],
        "last_said": last_said,
        "shipped": _landed(text, SHIPPED),
        "partial": _landed(text, PARTIAL),
        "open_questions": _items(fields["open_questions"]),
        "decisions": _items(fields["decisions"]),
        "needs": _labelled(text, NEEDS),
        # unknown when an entry has no time that can be read: it may be the first one
        "started_before": before if before or all_dated else None,
        "written_since": since,
        "ledger": page["path"],
    }


def _ledgers_in(
    folder: Path, window: Window, *, machine: str, links: bool = True
) -> Iterator[dict]:
    """A record per ledger of ``folder`` that may have something from ``window``. One that
    cannot be read is an ``unread`` record and costs no other; so is a symlink where
    ``links`` is false: another machine's folder may only say what is in it."""
    from crowsnest.ledger import read_ledger_file

    for path in sorted(folder.glob("*.md")):
        if path.name.startswith("."):
            continue
        try:
            if not links and path.is_symlink():
                raise ValueError("it is a link to another file")
            if path.stat().st_mtime < window.since.timestamp():
                continue
            if not path.is_file():
                raise ValueError("it is not a file")
            page = read_ledger_file(path)
            if not page["exists"]:
                raise ValueError("it could not be opened")
            record = _session(page, machine=machine, window=window)
        except Exception as exc:  # noqa: BLE001 -- one ledger never costs the others
            why = str(exc) or type(exc).__name__
            record = {
                "kind": "unread",
                "machine": machine,
                "name": path.name,
                "why": why,
            }
        if record is not None:
            yield record


def from_ledgers(ledger_dir: str | Path | None = None, *, machine: str = "") -> Source:
    """This machine's ledgers written in the window, or since."""

    def read(window: Window) -> Iterator[dict]:
        from crowsnest.ledger import ledger_dir as folder_of
        from crowsnest.ledger_mirror import machine_name

        yield from _ledgers_in(
            folder_of(ledger_dir), window, machine=machine or machine_name()
        )

    return read


def from_mirrors(folder: str | Path, *, skip: Iterable[str] | None = None) -> Source:
    """The ledgers other machines push here: one folder per machine under ``folder``, each
    named by its stamp (:data:`crowsnest.ledger_mirror.MIRROR_STAMP`), else by its folder.

    ``skip`` (default: this machine) are machines read some other way; each folder left out
    for it yields a ``skipped`` record, since two machines may share a name. A mirror last
    pushed well before the window's end yields a ``late`` record: its silence is not news.
    Links are not followed: a machine may only say what is in its own folder.
    """

    def read(window: Window) -> Iterator[dict]:
        from crowsnest.ledger_mirror import MIRROR_STAMP, machine_name

        left_out = {machine_name()} if skip is None else set(skip)
        root = Path(folder).expanduser()
        folders = (p for p in root.iterdir() if p.is_dir() and p.name[0] != ".")
        for where in sorted(folders):
            if where.is_symlink():
                yield {
                    "kind": "unread",
                    "machine": where.name,
                    "name": "its folder",
                    "why": "it is a link to another folder",
                }
                continue
            try:
                told = where / MIRROR_STAMP
                plain = told.is_file() and not told.is_symlink()  # a pipe would hang
                stamp = json.loads(told.read_text("utf-8")) if plain else {}
            except (OSError, ValueError, RecursionError):
                stamp = {}
            stamp = stamp if isinstance(stamp, dict) else {}
            machine = str(stamp.get("machine") or where.name)
            if machine in left_out:
                yield {"kind": "skipped", "machine": machine, "folder": where.name}
                continue
            pushed = str(stamp.get("pushed_at") or "")
            if _late(pushed, window.until):
                yield {"kind": "late", "machine": machine, "pushed_at": pushed}
            yield from _ledgers_in(where, window, machine=machine, links=False)

    return read


def _late(pushed: str, until: datetime) -> bool:
    moment = _time_in(pushed)
    return moment is None or (until - moment).total_seconds() > MIRROR_LATE_S


def _gh_search(argv: list[str]) -> list[dict]:
    if not shutil.which("gh"):
        raise ValueError("needs the gh CLI on PATH")
    done = subprocess.run(
        ["gh", "search", *argv],
        capture_output=True, text=True, check=False, timeout=GH_TIMEOUT_S,
    )  # fmt: skip
    if done.returncode:
        said = (done.stderr or done.stdout).strip().splitlines()
        raise ValueError(f"gh search {argv[0]}: {said[-1] if said else 'failed'}")
    found = json.loads(done.stdout or "[]")
    return found if isinstance(found, list) else []


def from_github(
    author: str = "@me", *, search: Callable[[list[str]], list[dict]] = _gh_search
) -> Source:
    """The pull requests ``author`` merged and the issues they opened in the window, private
    repositories' included: two ``gh`` searches."""

    def read(window: Window) -> Iterator[dict]:
        utc = [
            t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            for t in (window.since, window.until)
        ]
        span = "..".join(utc)
        for kind, what, when, field in (
            ("merged", "prs", f"--merged-at={span}", "closedAt"),
            ("opened", "issues", f"--created={span}", "createdAt"),
        ):
            argv = [
                what, f"--author={author}", when,
                f"--limit={GH_LIMIT}", f"--json=url,title,{field}",
            ]  # fmt: skip
            found = search(argv)
            for item in found:
                yield {
                    "kind": kind,
                    "url": str(item.get("url") or ""),
                    "title": str(item.get("title") or ""),
                    "at": str(item.get(field) or ""),
                }
            if len(found) >= GH_LIMIT:
                yield {"kind": "cut", "what": kind, "limit": GH_LIMIT}

    return read


def collect(window: Window, *, sources: Mapping[str, Source]) -> dict:
    """Every source's records for ``window``, by kind: ``{since, until, sessions, merged,
    opened, unsure, unread, late, skipped, cut, failed}``, newest first. ``failed`` maps a source to why it gave
    nothing more; what it gave before failing is kept."""
    kinds: dict[str, list[dict]] = {
        "session": [], "merged": [], "opened": [], "unsure": [], "unread": [],
        "late": [], "skipped": [], "cut": [],
    }  # fmt: skip
    failed = {}
    for name, source in sources.items():
        try:
            for record in source(window):
                kinds.setdefault(record["kind"], []).append(record)
        except Exception as exc:  # noqa: BLE001 -- one source never costs the others
            failed[name] = str(exc) or type(exc).__name__
    for found in kinds.values():
        found.sort(key=lambda r: str(r.get("at") or ""), reverse=True)
    return {
        "since": window.since.isoformat(timespec="seconds"),
        "until": window.until.isoformat(timespec="seconds"),
        "sessions": kinds.pop("session"),
        **kinds,
        "failed": failed,
    }


# --------------------------------------------------------------------------------------
# The page


def _line(text: str) -> str:
    """One line of the page: no control or direction characters, bounded, and through the
    digest's own cleaning."""
    from crowsnest.courier import printable
    from crowsnest.digest import clean
    from crowsnest.live import shown_line

    return clean(shown_line(printable(str(text)), limit=LINE_SHOWN))


def _plural(n: int, one: str) -> str:
    return f"{n} {one}" if n == 1 else f"{n} {one}s"


#: Beside a session whose ledger covers more than the window.
WIDER = "\u2020"
WIDER_SAYS = (
    f"{WIDER} its ledger covers more than this time (begun earlier, written again since, or "
    "with no date for when it began): some of its lines may be older or newer"
)


def _wider(session: Mapping) -> bool:
    return session.get("started_before") is not False or bool(
        session.get("written_since")
    )


def _who(session: Mapping) -> str:
    mark = f" {WIDER}" if _wider(session) else ""
    return f"**{_line(session['name'])}** ({_line(session.get('machine') or '?')}){mark}"


def _clock(stamp: str, *, zone: bool = True) -> str:
    moment = datetime.fromisoformat(stamp)
    return moment.strftime("%Y-%m-%d %H:%M" + (" %Z" if zone else ""))


def render(found: Mapping) -> str:
    """``found`` (:func:`collect`'s result) as Markdown: the counts, what needs somebody,
    what shipped, then each session's last words."""
    sessions = found["sessions"]
    machines = list(dict.fromkeys(s.get("machine") or "?" for s in sessions))
    since, until = found["since"], found["until"]
    same = datetime.fromisoformat(since).tzinfo == datetime.fromisoformat(until).tzinfo
    out = [
        f"# What {_plural(len(sessions), 'session')} did",
        "",
        f"{_clock(since, zone=not same)} to {_clock(until)}",
        "",
        "| machine | sessions | lines shipped | open questions |",
        "|---|---|---|---|",
    ]
    for machine in machines:
        own = [s for s in sessions if (s.get("machine") or "?") == machine]
        shipped = sum(len(s.get("shipped") or ()) for s in own)
        asks = sum(len(s.get("open_questions") or ()) for s in own)
        cell = _line(machine).replace("|", "\\|")
        out.append(f"| {cell} | {len(own)} | {shipped} | {asks} |")
    if any(map(_wider, sessions)):
        out += ["", WIDER_SAYS]
    out += [
        f"\n`{_code(r['folder'])}` was left out: {_line(r['machine'])} is read another way"
        for r in found.get("skipped") or ()
    ]
    notes = [
        f"{_line(r['machine'])} last sent its ledgers {_line(r['pushed_at'] or 'at an unknown time')}: "
        "it may have done more"
        for r in found.get("late") or ()
    ]
    if unsure := found.get("unsure"):
        names = ", ".join(f"{_line(r['name'])} ({_line(r['machine'])})" for r in unsure)
        notes.append(
            f"{_plural(len(unsure), 'session')} wrote again since, and may have worked in "
            f"this time: {names}"
        )
    notes += [
        f"{_line(r['name'])} ({_line(r['machine'])}) was not read: {_line(r['why'])}"
        for r in found.get("unread") or ()
    ]
    notes += [
        f"only the first {r['limit']} {_line(r['what'])} are listed"
        for r in found.get("cut") or ()
    ]
    notes += [
        f"{_line(name)} could not be read: {_line(why)}"
        for name, why in (found.get("failed") or {}).items()
    ]
    out += ["", *(f"- ⚠ {note}" for note in notes)] if notes else []

    def section(title: str, lines: list[str]) -> None:
        if lines:
            out.extend(["", f"## {title}", "", *lines])

    def per_session(*keys: str) -> list[str]:
        return [
            f"- {_who(s)}: {_line(text)}"
            for s in sessions
            for key in keys
            for text in s.get(key) or ()
        ]

    section(
        "Open questions, and what is left to do", per_session("open_questions", "needs")
    )
    for title, key in (
        ("Shipped, in the sessions' words", "shipped"),
        ("Landed in part", "partial"),
    ):
        lines = []
        for s in sessions:
            if s.get(key):
                lines.append(f"- {_who(s)}")
                lines += [f"    - {_line(text)}" for text in s[key]]
        section(title, lines)
    for title, kind in (("Pull requests merged", "merged"), ("Issues opened", "opened")):
        rows = found.get(kind) or []
        section(
            f"{title} ({len(rows)})",
            [f"- [{_link_text(r['title'])}]({_line(r['url'])})" for r in rows],
        )
    section("Decisions", per_session("decisions"))
    section(
        "Every session",
        [
            f"- {_who(s)}: {_line(s.get('last_said') or s.get('state') or 'said nothing')}"
            for s in sessions
        ],
    )
    return "\n".join(out) + "\n"


def _code(text: str) -> str:
    return _line(text).replace("`", "'")


def _link_text(title: str) -> str:
    """A title inside ``[...]``: its brackets escaped, so it cannot end the link."""
    return re.sub(r"([\[\]])", r"\\\1", _line(title).replace("\\", "\\\\")) or "untitled"
