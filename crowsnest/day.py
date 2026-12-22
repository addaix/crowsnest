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
A ledger begun before the window says so (``started_before``), in the data and on the page.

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
from datetime import datetime, timezone
from pathlib import Path

__all__ = [
    "NEEDS",
    "SHIPPED",
    "Window",
    "collect",
    "from_github",
    "from_ledgers",
    "from_mirrors",
    "render",
]

#: The ledger lines that say what a session shipped, and the ones that say what is left for
#: somebody else, by their label (``closed: owner/repo#4 <url>``).
SHIPPED = ("closed", "partial", "noissue")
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
    """The time a digest covers, ``since`` up to ``until``, both aware."""

    since: datetime
    until: datetime

    @classmethod
    def of(cls, since: str = "today", *, until: str = "", now: datetime | None = None):
        """From what a person types: ``today`` (this machine's midnight), a span back
        (``90m``, ``24h``, ``3d``) or an ISO time.

        >>> now = datetime(2026, 2, 1, 12, tzinfo=timezone.utc)
        >>> Window.of('2h', now=now).since.isoformat()
        '2026-02-01T10:00:00+00:00'
        """
        from crowsnest.eventlog import since_of

        now = now or datetime.now(timezone.utc)
        if since == "today":
            start = now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        else:
            start = since_of(since, now=now)
        if start is None:
            raise ValueError("a digest needs a start: today, 24h, 3d or an ISO time")
        end = since_of(until, now=now) or now
        if end <= start:
            raise ValueError(f"the window ends ({end}) before it starts ({start})")
        return cls(start, end)

    def holds(self, moment: float) -> bool:
        return self.since.timestamp() <= moment <= self.until.timestamp()


Source = Callable[[Window], Iterable[dict]]


def _items(value: str) -> list[str]:
    """A field's lines, bullets off, the ones that say nothing left out.

    >>> _items('- squash or rebase?\\n- none')
    ['squash or rebase?']
    """
    lines = (re.sub(r"^\s*[-*]\s+", "", x).strip() for x in (value or "").splitlines())
    return [x for x in lines if not _says_nothing(x)]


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


def _session(page: Mapping, *, machine: str, window: Window) -> dict:
    """One ledger as a ``session`` record."""
    from crowsnest.ledger import session_entries, split_stamp

    fields, text = page["fields"], page["text"]
    entries = session_entries(fields["sessions"])
    first = min((e["first_seen"] for e in entries if e["first_seen"]), default="")
    return {
        "kind": "session",
        "name": page["name"],
        "machine": machine,
        "at": datetime.fromtimestamp(page["updated_at"], timezone.utc).isoformat(
            timespec="seconds"
        ),
        "state": fields["state"],
        "last_said": split_stamp(fields["last_said"])[1],
        "shipped": _labelled(text, SHIPPED),
        "open_questions": _items(fields["open_questions"]),
        "decisions": _items(fields["decisions"]),
        "needs": _labelled(text, NEEDS),
        "started_before": _before(first, window.since),
        "ledger": page["path"],
    }


def _before(first: str, since: datetime) -> bool:
    """Whether a ledger was begun before ``since``; one with no readable date was not said
    to be."""
    from crowsnest.eventlog import since_of

    try:
        moment = since_of(first)
    except ValueError:
        return False
    return moment is not None and moment < since


def _ledgers_in(folder: Path, window: Window) -> Iterator[dict]:
    from crowsnest.ledger import read_ledger

    for path in sorted(folder.glob("*.md")):
        try:
            if not window.holds(path.stat().st_mtime):
                continue
        except OSError:
            continue  # moved away since the listing
        yield read_ledger(path.stem, ledger_dir=folder)


def from_ledgers(ledger_dir: str | Path | None = None, *, machine: str = "") -> Source:
    """This machine's ledgers written in the window."""

    def read(window: Window) -> Iterator[dict]:
        from crowsnest.ledger import ledger_dir as folder_of
        from crowsnest.ledger_mirror import machine_name

        for page in _ledgers_in(folder_of(ledger_dir), window):
            yield _session(page, machine=machine or machine_name(), window=window)

    return read


def from_mirrors(folder: str | Path, *, skip: Iterable[str] | None = None) -> Source:
    """The ledgers other machines push here: one folder per machine under ``folder``, each
    named by its stamp (:data:`crowsnest.ledger_mirror.MIRROR_STAMP`), else by its folder.

    ``skip`` (default: this machine) are machines read some other way. A mirror last pushed
    well before the window's end yields a ``late`` record: its silence is not news.
    """

    def read(window: Window) -> Iterator[dict]:
        from crowsnest.ledger_mirror import MIRROR_STAMP, machine_name

        left_out = {machine_name()} if skip is None else set(skip)
        root = Path(folder).expanduser()
        for where in sorted(p for p in root.iterdir() if p.is_dir()):
            try:
                stamp = json.loads((where / MIRROR_STAMP).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                stamp = {}
            stamp = stamp if isinstance(stamp, dict) else {}
            machine = str(stamp.get("machine") or where.name)
            if machine in left_out:
                continue
            pushed = str(stamp.get("pushed_at") or "")
            if _late(pushed, window.until):
                yield {"kind": "late", "machine": machine, "pushed_at": pushed}
            for page in _ledgers_in(where, window):
                yield _session(page, machine=machine, window=window)

    return read


def _late(pushed: str, until: datetime) -> bool:
    from crowsnest.eventlog import since_of

    try:
        moment = since_of(pushed)
    except ValueError:
        moment = None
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
    opened, late, cut, failed}``, newest first. ``failed`` maps a source to why it gave
    nothing more; what it gave before failing is kept."""
    kinds: dict[str, list[dict]] = {
        "session": [], "merged": [], "opened": [], "late": [], "cut": [],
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
    from crowsnest.digest import clean

    text = " ".join(str(text).split())
    return clean(text if len(text) <= LINE_SHOWN else text[: LINE_SHOWN - 1] + "…")


def _plural(n: int, one: str) -> str:
    return f"{n} {one}" if n == 1 else f"{n} {one}s"


def _who(session: Mapping) -> str:
    return f"**{_line(session['name'])}** ({_line(session.get('machine') or '?')})"


def render(found: Mapping) -> str:
    """``found`` (:func:`collect`'s result) as Markdown: the counts, what needs somebody,
    what shipped, then each session's last words."""
    sessions = found["sessions"]
    machines = list(dict.fromkeys(s.get("machine") or "?" for s in sessions))
    start, end = (
        datetime.fromisoformat(found[k]).strftime("%Y-%m-%d %H:%M")
        for k in ("since", "until")
    )
    zone = datetime.fromisoformat(found["until"]).strftime("%Z")
    out = [
        f"# What {_plural(len(sessions), 'session')} did",
        "",
        f"{start} to {end} {zone}",
        "",
        "| machine | sessions | lines shipped | open questions |",
        "|---|---|---|---|",
    ]
    for machine in machines:
        own = [s for s in sessions if (s.get("machine") or "?") == machine]
        shipped = sum(len(s.get("shipped") or ()) for s in own)
        asks = sum(len(s.get("open_questions") or ()) for s in own)
        out.append(f"| {_line(machine)} | {len(own)} | {shipped} | {asks} |")
    notes = [
        f"{_line(r['machine'])} last sent its ledgers {_line(r['pushed_at'] or 'at an unknown time')}: "
        "it may have done more"
        for r in found.get("late") or ()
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
    shipped = []
    for s in sessions:
        if s.get("shipped"):
            older = " (this ledger began earlier: some may be older)"
            shipped.append(f"- {_who(s)}{older if s.get('started_before') else ''}")
            shipped += [f"    - {_line(text)}" for text in s["shipped"]]
    section("Shipped, in the sessions' words", shipped)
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


def _link_text(title: str) -> str:
    """A title inside ``[...]``: its brackets escaped, so it cannot end the link."""
    return re.sub(r"([\[\]])", r"\\\1", _line(title).replace("\\", "\\\\")) or "untitled"
