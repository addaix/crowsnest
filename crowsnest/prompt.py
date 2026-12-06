"""What a session has typed and not sent: read off its tmux pane (#377).

Closing a session throws away whatever sits in its prompt box, and nothing else holds it:
the transcript records a prompt only once it is sent. So the reaper keeps a session whose
box holds text (:func:`crowsnest.guard.check_prompt_empty`).

The box
    Claude Code draws it between two rule lines of ``─``, its first line opening with
    ``❯``. An empty box often shows a *suggestion* there, drawn dim (SGR 2), which a plain
    ``tmux capture-pane -p`` cannot tell from typed text. :func:`unsent_text` reads the
    pane *with* its escapes (``-e``) and keeps only text that is not dim.
The pane
    :func:`dflt_peek` finds the session's pane by pid: the pane whose process is the
    ``claude`` process or its parent (the shell a spawner started it in), listed once per
    run with ``tmux list-panes -a``. A session with no tmux pane (an iTerm tab, a plain
    terminal, a Remote Control session) has nothing to read, and :func:`dflt_peek` says
    so with ``None``.

Seam: the ``peek=`` field of :class:`crowsnest.guard.ReapContext`, ``(session) -> str |
None``; ``xa``'s pane reader is its replacement on another host.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import MutableMapping

#: A control sequence that sets graphic rendition, and any other CSI sequence.
_CSI = re.compile(r"\x1b\[([0-9;:]*)([A-Za-z])")

#: The first character of the prompt box's first line.
PROMPT_MARK = "❯"

#: A rule line: at least this many ``─`` at its start (the top one ends with a label).
_RULE = re.compile(r"^\s*─{8,}")

#: Seconds a tmux call may take.
TMUX_TIMEOUT_S = 5.0


def _visible(line: str) -> str:
    return _CSI.sub("", line)


def _undimmed(line: str) -> str:
    """``line``'s text without escapes and without anything drawn dim.

    >>> _undimmed('\\x1b[39m❯ \\x1b[2mTry this\\x1b[0m')
    '❯ '
    >>> _undimmed('❯ fix the \\x1b[1mbug\\x1b[0m')
    '❯ fix the bug'
    >>> _undimmed('\\x1b[2;38;5;246mdim\\x1b[22m plain')
    ' plain'
    """
    out, dim, at = [], False, 0
    for m in _CSI.finditer(line):
        if not dim:
            out.append(line[at : m.start()])
        at = m.end()
        if m.group(2) != "m":
            continue
        codes = [c for c in re.split(r"[;:]", m.group(1)) if c] or ["0"]
        for code in codes:
            if code == "2":
                dim = True
            elif code in ("0", "22"):
                dim = False
    if not dim:
        out.append(line[at:])
    return "".join(out)


def unsent_text(pane: str) -> str | None:
    """The text typed in the last prompt box of ``pane`` (captured with escapes), ``""``
    when the box is empty or shows only a dim suggestion, ``None`` when no box is found.

    >>> rule = '\\x1b[38;5;244m' + '─' * 20 + '\\x1b[39m'
    >>> unsent_text('\\n'.join([rule, '❯ \\x1b[2mTry "fix"\\x1b[0m', rule, 'footer']))
    ''
    >>> unsent_text('\\n'.join([rule, '❯ please land', '  it now', rule]))
    'please land\\nit now'
    >>> unsent_text('no box here') is None
    True
    """
    lines = pane.splitlines()
    rules = [i for i, line in enumerate(lines) if _RULE.match(_visible(line))]
    for top, bottom in zip(reversed(rules[:-1]), reversed(rules[1:])):
        box = lines[top + 1 : bottom]
        if box and _visible(box[0]).lstrip().startswith(PROMPT_MARK):
            first = _undimmed(box[0]).lstrip()
            first = first.removeprefix(PROMPT_MARK)
            text = [first.strip(), *(_undimmed(line).strip() for line in box[1:])]
            return "\n".join(t for t in text if t)
    return None


def _tmux(*args: str) -> str | None:
    try:
        done = subprocess.run(
            ["tmux", *args],
            capture_output=True,
            text=True,
            check=False,
            timeout=TMUX_TIMEOUT_S,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def panes(*, tmux=_tmux) -> dict[int, str]:
    """Every tmux pane on this machine: its process id to its pane id (``%3``)."""
    out = tmux("list-panes", "-a", "-F", "#{pane_pid} #{pane_id}") or ""
    found = {}
    for line in out.splitlines():
        pid, _, pane = line.strip().partition(" ")
        if pid.isdigit() and pane:
            found[int(pid)] = pane
    return found


def parent_pid(pid: int) -> int | None:
    """``pid``'s parent, or ``None`` when it cannot be read."""
    try:
        done = subprocess.run(
            ["ps", "-o", "ppid=", "-p", str(pid)],
            capture_output=True,
            text=True,
            check=False,
            timeout=TMUX_TIMEOUT_S,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = done.stdout.strip()
    return int(text) if text.isdigit() else None


def dflt_peek(
    session, *, memo: MutableMapping | None = None, tmux=_tmux, parent=parent_pid
) -> str | None:
    """The session's pane, captured with its escapes; ``None`` when it has no tmux pane.

    Raises :class:`OSError` when it has one that cannot be captured, so the check keeps
    the session rather than reading an unreadable pane as empty.
    """
    memo = {} if memo is None else memo
    if "panes" not in memo:
        memo["panes"] = panes(tmux=tmux)
    found: dict[int, str] = memo["panes"]
    pid = int(session.pid)
    pane = found.get(pid)
    if pane is None:
        up = parent(pid)
        pane = found.get(up) if up else None
    if pane is None:
        return None
    text = tmux("capture-pane", "-p", "-e", "-t", pane)
    if text is None:
        raise OSError(f"tmux could not capture pane {pane}")
    return text
