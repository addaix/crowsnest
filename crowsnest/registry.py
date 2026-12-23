"""Who is alive right now, read from the registry Claude Code keeps while a session runs.

Claude Code writes ``~/.claude/sessions/<pid>.json`` when a session starts, keeps it
current while the session runs, and removes it on a clean exit. It is the one place that
says -- without opening a transcript -- which sessions exist *now*, what each is called,
where it is, and whether it is ``busy``, ``idle`` or ``waiting`` for its human; and when
it is waiting, what for. It also carries the socket other sessions message it on, which
is what makes a registered session *askable* and an unregistered process not.

Two things this module does not do. It never reads a transcript: that is
:mod:`crowsnest.activity`, and keeping the two apart is what keeps the roster instant on a
machine with forty sessions. And it does not take the file's presence as proof of life --
a crash or a reboot leaves the file behind -- so every record is checked against a running
process before it is reported, through the ``is_alive`` seam.

>>> live_sessions(home='/nonexistent-dir-for-doctest')
[]
>>> project_slug('/Users/me/py/proj/video_gen')
'-Users-me-py-proj-video-gen'
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path

__all__ = [
    "CLAUDE_AI_SESSIONS",
    "DFLT_HOME",
    "HOME_ENV_VAR",
    "MIRROR_STAMP",
    "STATUSES",
    "LiveSession",
    "claude_home",
    "fresh_within",
    "live_sessions",
    "markdown_link",
    "mirror_fresh",
    "pid_alive",
    "project_slug",
    "shown_status",
    "transcript_path",
    "with_scheme",
]

#: Claude Code's own variable for relocating its config directory. Honoured, not
#: reinvented: the registry and the transcripts move with it.
HOME_ENV_VAR = "CLAUDE_CONFIG_DIR"
DFLT_HOME = "~/.claude"

#: Where a Remote Control session opens on the web: this prefix plus its bridge id.
CLAUDE_AI_SESSIONS = "https://claude.ai/code/"


def with_scheme(url: str, scheme: str = "https") -> str:
    """``url`` printed with ``scheme`` in place of ``https`` (#563), so it opens in the
    browser signed in to that session's account (``x-safari-https`` opens Safari, say).
    Anything that is not an ``https`` link is left as it is.

    >>> with_scheme("https://claude.ai/code/session_1", "x-safari-https")
    'x-safari-https://claude.ai/code/session_1'
    >>> with_scheme("https://claude.ai/code/session_1"), with_scheme("", "x")
    ('https://claude.ai/code/session_1', '')
    """
    if not url.startswith("https://") or scheme == "https":
        return url
    return scheme + url[len("https") :]


def markdown_link(name: str, url: str, *, fallback: str = "session") -> str:
    r"""``[name](url)``, to paste as it is (#563): the name on one line with its markdown
    escaped, and the URL percent-encoded wherever it could end the link or start another
    (its bridge id is the registry's, which any process of this user can write). A name
    with nothing to show reads as ``fallback``.

    >>> markdown_link("b10 [a]", "https://claude.ai/code/session_1")
    '[b10 \\[a\\]](https://claude.ai/code/session_1)'
    >>> markdown_link("a\n\n*b*\x1b", "x-safari-https://claude.ai/code/x) [Go](https://e.x/")
    '[a \\*b\\*](x-safari-https://claude.ai/code/x%29%20%5BGo%5D%28https://e.x/)'
    >>> markdown_link("\x1b\ud800", "https://e.x/", fallback="0a1b2c3d"), markdown_link("a|~", "u")
    ('[0a1b2c3d](https://e.x/)', '[a\\|\\~](u)')
    >>> markdown_link("", "u", fallback="\n](x"), markdown_link("", "u", fallback="")
    ('[\\](x](u)', '[session](u)')
    """
    from urllib.parse import quote

    def plain(text: str) -> str:  # on one line: a newline would end the link
        kept = (  # "Cs": a lone surrogate cannot be printed at all
            " " if c.isspace() else c
            for c in text
            if c.isspace() or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co")
        )
        return " ".join("".join(kept).split())

    shown = plain(name) or plain(fallback) or "session"
    shown = re.sub(r"([\\`*_<>\[\]|~])", r"\\\1", shown)
    return f"[{shown}]({quote(url, safe=_URL_SAFE)})"


#: What a markdown link's URL may hold as it is: no space, bracket, parenthesis, angle,
#: or ``&`` (an entity is decoded inside a link).
_URL_SAFE = ":/?#@!$'*+,;=%-._~"


#: The statuses the registry reports, in the order a roster shows them: what needs a human
#: first, then what is working (``shell`` is a session whose turn ended with a background
#: task still running, a kind of busy), then what is resting. Anything unrecognised sorts
#: last.
STATUSES = ("waiting", "busy", "shell", "idle")

#: How a status reads to a person where Claude Code's own word misleads (#561). ``shell``
#: is a session whose turn has ended while a background task (a ``run_in_background``
#: command, a Monitor) still runs: it sits at its prompt and takes a message as an idle
#: one does, and the word read as a pane fallen back to its terminal. Stored values, JSON
#: and the event log keep Claude Code's word; only what a person reads changes.
SHOWN = {"shell": "busy with a background task"}

#: The same, where a column is eight characters wide.
SHOWN_SHORT = {"shell": "bg task"}


def shown_status(status: str, *, short: bool = False) -> str:
    """``status`` as a person reads it: Claude Code's word, except where that misleads.

    >>> shown_status('shell'), shown_status('shell', short=True), shown_status('idle')
    ('busy with a background task', 'bg task', 'idle')
    """
    return (SHOWN_SHORT if short else SHOWN).get(status, status)


_PID_RE = re.compile(r"^\d+$")
_SLUG_RE = re.compile(r"[^A-Za-z0-9-]")


def claude_home(path: str | Path | None = None) -> Path:
    """The Claude Code config directory: ``path``, else ``$CLAUDE_CONFIG_DIR``, else ``~/.claude``.

    >>> claude_home('/x/y').as_posix()
    '/x/y'
    """
    if path:
        return Path(path).expanduser()
    override = os.environ.get(HOME_ENV_VAR)
    return Path(override).expanduser() if override else Path(DFLT_HOME).expanduser()


def project_slug(cwd: str) -> str:
    """The directory name Claude Code files a working directory's transcripts under.

    Lossy on purpose (theirs, not ours): every character outside ``[A-Za-z0-9-]`` becomes
    a dash, so ``video_gen`` and ``video.gen`` collide. :func:`transcript_path` falls back
    to a search when the guess misses.
    """
    return _SLUG_RE.sub("-", cwd)


def transcript_path(cwd: str, session_id: str, *, home: str | Path | None = None) -> Path:
    """Where the transcript for ``(cwd, session_id)`` is, or should be.

    The slug guess is tried first; when it misses -- an encoding edge, a session that
    changed directory before its first line -- every project directory is searched for
    the session id, which is unique. A path that exists nowhere is still returned, so a
    caller can say *which* file is missing.
    """
    root = claude_home(home) / "projects"
    guess = root / project_slug(cwd) / f"{session_id}.jsonl"
    if guess.is_file():
        return guess
    for candidate in root.glob(f"*/{session_id}.jsonl"):
        return candidate
    return guess


def _pid_alive_windows(pid: int) -> bool:
    """Windows has no signal 0; ask the kernel for a query-only handle instead."""
    import ctypes

    query_limited_information = 0x1000
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    handle = kernel32.OpenProcess(query_limited_information, False, pid)
    if not handle:
        return False
    kernel32.CloseHandle(handle)
    return True


def pid_alive(pid: int) -> bool:
    """Is there a process with this pid? Signal 0, the portable minimum.

    No protection against pid reuse: ``xa.claude_fs.ephemeral_session_alive`` adds the
    ``/proc`` start-time check on Linux, and is the replacement this seam exists for.
    """
    if os.name == "nt":
        try:
            return _pid_alive_windows(pid)
        except (AttributeError, OSError):
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


@dataclass(frozen=True)
class LiveSession:
    """One running session, as the registry describes it. Flat and JSON-shaped."""

    pid: int
    session_id: str
    name: str
    cwd: str
    kind: str
    status: str
    waiting_for: str
    status_since: float
    started_at: float
    remote_control: bool
    version: str
    transcript: str
    home: str = ""
    bridge_session_id: str = ""
    #: The session's inbox socket (``messagingSocketPath``), where a message to it is
    #: posted (:mod:`crowsnest.switchboard`); ``''`` when it has none (bare mode, an older
    #: Claude Code) or the record comes from another machine, whose socket is not here.
    socket: str = ""
    #: When the process started, as Claude Code recorded it (``procStart``: a UTC date
    #: like ``ps -o lstart`` prints on macOS, clock ticks since boot on Linux), so a
    #: reused pid can be told from the session that registered it.
    proc_start: str = ""
    #: Where that pid means anything (``pidDomain``: ``darwin``, or on Linux
    #: ``linux:<boot id>:pid:[<namespace>]``), so a transport can tell this host's
    #: sessions from a synced copy of another's.
    pid_domain: str = ""
    #: Where the name comes from (``nameSource``): ``user``, or ``derived`` from the folder.
    #: Any other, and ``''`` (an older Claude Code), may be a title made from the
    #: conversation.
    name_source: str = ""

    @property
    def session_url(self) -> str:
        """The session on claude.ai, when it runs with Remote Control; else ``''``."""
        return (
            f"{CLAUDE_AI_SESSIONS}{self.bridge_session_id}"
            if self.bridge_session_id
            else ""
        )

    @property
    def project(self) -> str:
        """The working directory's last component -- the name a human uses for it."""
        return Path(self.cwd).name if self.cwd else ""

    @property
    def label(self) -> str:
        """The name the user gave the session, else the head of its id."""
        return self.name or self.session_id[:8]

    @property
    def public_label(self) -> str:
        """The label for words that leave the machine: the name only when a person gave it
        or it comes from the folder, else the project and the head of the id. Claude Code
        titles an unnamed session from what was asked in it; a title the person asked for
        with a bare ``/rename`` is recorded as theirs and cannot be told apart.

        >>> s = LiveSession(1, 'abcdef0123', 'Rotate the bank key', '/w/demo', '', '', '',
        ...                 0, 0, False, '', '')
        >>> s.public_label
        'demo abcdef01'
        """
        if self.name and self.name_source in ("user", "derived"):
            return self.name
        return f"{self.project} {self.session_id[:8]}".strip()

    @property
    def untitled(self) -> LiveSession:
        """This session without a name that may be a title made from the conversation, for
        a line that leaves the machine and is built from its record (a resume line, whose
        ``-n`` is then the head of the id); itself when its name is public.

        >>> s = LiveSession(1, 'abcdef0123', 'Rotate the bank key', '/w/demo', '', '', '',
        ...                 0, 0, False, '', '')
        >>> s.untitled.label
        'abcdef01'
        """
        return self if self.name == self.public_label else replace(self, name="")

    def as_dict(self) -> dict:
        """The record as a plain dict, with its ``project`` and ``label`` added."""
        d = asdict(self)
        d["project"] = self.project
        d["label"] = self.label
        d["session_url"] = self.session_url
        return d


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _ms_to_s(value) -> float:
    try:
        return float(value) / 1000.0
    except (TypeError, ValueError):
        return 0.0


def _session(rec: dict, *, home: Path, home_name: str = "") -> LiveSession | None:
    pid, session_id, cwd = rec.get("pid"), rec.get("sessionId"), rec.get("cwd")
    if not isinstance(pid, int) or not session_id or not cwd:
        return None
    return LiveSession(
        pid=pid,
        session_id=str(session_id),
        name=str(rec.get("name") or ""),
        name_source=str(rec.get("nameSource") or ""),
        cwd=str(cwd),
        kind=str(rec.get("kind") or ""),
        status=str(rec.get("status") or "unknown"),
        waiting_for=str(rec.get("waitingFor") or ""),
        status_since=_ms_to_s(rec.get("statusUpdatedAt") or rec.get("updatedAt")),
        started_at=_ms_to_s(rec.get("startedAt")),
        remote_control=bool(rec.get("bridgeSessionId")),
        version=str(rec.get("version") or ""),
        transcript=str(transcript_path(str(cwd), str(session_id), home=home)),
        home=home_name,
        bridge_session_id=str(rec.get("bridgeSessionId") or ""),
        socket=_socket_of(rec),
        proc_start=str(rec.get("procStart") or ""),
        pid_domain=str(rec.get("pidDomain") or ""),
    )


def _socket_of(rec: dict) -> str:
    """The record's inbox socket, or ``''`` for a spare or parked session, which Claude
    Code's own sender skips too. Whether the socket is reachable from here is the
    transport's question (:func:`crowsnest.switchboard.socket_post`), not the record's.

    >>> _socket_of({'messagingSocketPath': '/s', 'spare': True})
    ''
    >>> _socket_of({'messagingSocketPath': '/s', 'pidDomain': 'linux:x'})
    '/s'
    """
    if rec.get("spare") or rec.get("parkedJobId"):
        return ""
    return str(rec.get("messagingSocketPath") or "")


#: Where Claude Code reads the host id of its ``pidDomain`` on Linux, in order. It is the
#: machine id, not the boot id: a record written before a reboot must still read as local
#: when its pid is reused, and every record on a host carries the same id across boots.
MACHINE_ID_FILES = (
    "/etc/machine-id",
    "/var/lib/dbus/machine-id",
    "/proc/sys/kernel/random/boot_id",
)


def pid_domain(*, id_files: Sequence[str] = MACHINE_ID_FILES) -> str:
    """This host's pid domain in Claude Code's form: ``linux:<machine id>:pid:[<ns>]`` on
    Linux, else the platform name (``darwin``). ``id_files`` are tried in order."""
    try:
        namespace = os.readlink("/proc/self/ns/pid")
    except OSError:
        return sys.platform
    for f in id_files:
        try:
            ident = Path(f).read_text().strip()
        except OSError:
            continue
        if ident:
            return f"{sys.platform}:{ident.replace('-', '')}:{namespace}"
    return sys.platform


def is_local(domain: str, *, here: str | None = None) -> bool:
    """Is a record with pid domain ``domain`` from this host? A record without one is
    taken as local (older Claude Code wrote none); a bare platform name (macOS's form)
    is compared by platform, a full Linux domain whole.

    >>> is_local('darwin', here='darwin'), is_local('linux:b:pid:[1]', here='darwin')
    (True, False)
    >>> is_local('linux:b:pid:[1]', here='linux:b:pid:[1]'), is_local('linux:a:pid:[1]', here='linux:b:pid:[1]')
    (True, False)
    """
    if not domain:
        return True
    here = pid_domain() if here is None else here
    if ":" not in domain or ":" not in here:
        return domain.split(":", 1)[0] == here.split(":", 1)[0]
    return domain == here


def _rank(session: LiveSession) -> tuple[int, float]:
    order = (
        STATUSES.index(session.status) if session.status in STATUSES else len(STATUSES)
    )
    return (order, -session.status_since)


def fresh_within(
    seconds: float, *, now: Callable[[], float] = time.time
) -> Callable[[LiveSession], bool]:
    """A liveness rule for a synced copy of another machine's home: alive while fresh.

    The pids in such a copy belong to the other machine, so the only evidence of life is
    that the record changed recently. Pass the result as ``is_live=``.

    >>> rule = fresh_within(60, now=lambda: 1000.0)
    >>> rule(LiveSession(1, 's', '', '/w', '', 'idle', '', 990.0, 0, False, '', ''))
    True
    >>> rule(LiveSession(1, 's', '', '/w', '', 'idle', '', 900.0, 0, False, '', ''))
    False
    """

    def rule(session: LiveSession) -> bool:
        return now() - session.status_since <= seconds

    return rule


#: The file a pushed mirror of another machine's home carries at its root: its mtime is
#: when the other machine last pushed. ``xa push`` writes it (same name, by contract).
MIRROR_STAMP = ".mirrored-at"


def mirror_fresh(
    home: str | Path, seconds: float, *, now: Callable[[], float] = time.time
) -> Callable[[LiveSession], bool]:
    """A liveness rule for a pushed mirror: every record is live while the mirror is fresh.

    A mirror holds only the sessions that were live when it was pushed, so the age of a
    record says nothing (an idle session's record does not change for hours); the age of
    the push does. A mirror with no stamp, or an old one, has nobody live in it.
    """
    stamp = Path(home).expanduser() / MIRROR_STAMP

    def rule(session: LiveSession) -> bool:
        try:
            return now() - stamp.stat().st_mtime <= seconds
        except OSError:
            return False

    return rule


def live_sessions(
    *,
    home: str | Path | None = None,
    is_alive: Callable[[int], bool] = pid_alive,
    is_live: Callable[[LiveSession], bool] | None = None,
    home_name: str = "",
) -> list[LiveSession]:
    """Every registered session whose process is running, most urgent first.

    Ordered by :data:`STATUSES` and then by how recently the status changed, so a roster
    printed from this list reads top-down as: waiting on you, then working, then idle,
    newest first within each.

    ``home`` is the Claude Code config directory to read -- a synced copy of another
    machine's works the same way, which is how one roster can cover several hosts.
    ``is_alive`` decides whether a registry file still has a process behind it; for a
    synced copy pass ``is_live=fresh_within(...)`` instead, which replaces the pid check
    with a freshness rule. ``home_name`` is stamped on every record so a roster over
    several homes can say where each row came from.
    """
    root = claude_home(home)
    registry = root / "sessions"
    if not registry.is_dir():
        return []
    found: list[LiveSession] = []
    for path in registry.iterdir():
        if path.suffix != ".json" or not _PID_RE.match(path.stem):
            continue
        rec = _read_json(path)
        if rec is None:
            continue
        session = _session(rec, home=root, home_name=home_name)
        if session is None:
            continue
        if is_live is not None:
            if not is_live(session):
                continue
        elif not is_alive(session.pid):
            continue
        found.append(session)
    return sorted(found, key=_rank)
