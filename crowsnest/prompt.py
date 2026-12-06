"""What a session has typed and not sent: read off its tmux pane (#377).

Closing a session throws away whatever sits in its prompt box, and nothing else holds it:
the transcript records a prompt only once it is sent. So the reaper keeps a session whose
box holds text (:func:`crowsnest.guard.check_prompt_empty`).

The box
    Claude Code draws it between two rule lines of ``─`` at the bottom of the screen, its
    first line opening with ``❯``. An empty box often shows a *suggestion* there, drawn
    dim (SGR 2), which a plain ``tmux capture-pane -p`` cannot tell from typed text.
    :func:`unsent_text` reads the pane *with* its escapes (``-e``) and keeps only text
    that is not dim. Only the bottom pair of rules is read: a box that is not a ``❯``
    prompt there (a dialog, bash or memory mode) is "cannot tell", never an older box
    further up.
The pane
    :func:`dflt_peek` finds the session's pane by its terminal: the pane whose tty is the
    ``claude`` process's, so a session started through a wrapper or a nested shell is
    found as well. The panes are listed once per run. A session whose terminal is no
    tmux pane (an iTerm tab, a plain terminal) has nothing to read, and it says so with
    ``None``; a session that is not in the foreground of its pane (suspended behind
    another program) cannot be read, and that raises.
Failures keep
    Only "tmux is not installed" and "no tmux server is running" mean there are no panes.
    Any other failure to list or capture raises :class:`OSError`, which the reaper reads
    as "could not tell" and keeps the session. ``tmux`` is found on ``PATH`` or in the
    usual install places, since a scheduler's ``PATH`` often lacks Homebrew's.

Seam: the ``peek=`` field of :class:`crowsnest.guard.ReapContext`, ``(session) -> str |
None``, reachable through the ``ctx=`` of ``plan``, ``reap``, ``close`` and ``finished``;
``xa``'s pane reader is its replacement on another host.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Callable, MutableMapping, Sequence

#: A CSI sequence; group 1 its parameters, group 2 its final letter (``m`` for SGR).
_CSI = re.compile(r"\x1b\[([0-9;:?]*)([A-Za-z])")

#: An OSC sequence (a hyperlink, a title), ended by BEL or ST.
_OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")

#: The first character of the prompt box's first line.
PROMPT_MARK = "❯"

#: A rule line: at least this many ``─`` at its start (the top one ends with a label).
_RULE = re.compile(r"^\s*─{8,}")

#: Seconds a tmux or ps call may take.
TMUX_TIMEOUT_S = 5.0

#: Where tmux is installed when ``PATH`` does not say (a scheduler's ``PATH``).
TMUX_PLACES = ("/opt/homebrew/bin/tmux", "/usr/local/bin/tmux", "/usr/bin/tmux")

#: What tmux says when there is no server, so no panes (anything else is a failure).
_NO_SERVER = ("no server running", "error connecting to", "no such file or directory")


def _strip(line: str) -> str:
    return _CSI.sub("", _OSC.sub("", line))


def _dim_after(params: str, dim: bool) -> bool:
    """Whether text is dim after an SGR with ``params``, given whether it was before.

    Extended colours (``38``/``48``/``58`` then ``5;n`` or ``2;r;g;b``, with ``;`` or ``:``)
    are skipped whole, so a ``2`` among their values is never read as "dim".

    >>> _dim_after('2', False), _dim_after('22', True), _dim_after('', True)
    (True, False, False)
    >>> _dim_after('38;2;153;153;153', False), _dim_after('38:2::1:2:3', False)
    (False, False)
    >>> _dim_after('38;5;2', False), _dim_after('38;5;0', True), _dim_after('1;2', False)
    (False, True, True)
    """
    if ":" in params and ";" not in params:
        first = params.split(":", 1)[0]
        return dim if first in ("38", "48", "58") else _dim_after(first, dim)
    codes = params.split(";") if params else ["0"]
    i = 0
    while i < len(codes):
        code = codes[i].split(":", 1)[0] or "0"
        if code in ("38", "48", "58") and ":" not in codes[i]:
            kind = codes[i + 1] if i + 1 < len(codes) else ""
            i += 3 if kind == "5" else 5 if kind == "2" else 2
            continue
        if code == "2":
            dim = True
        elif code in ("0", "22"):
            dim = False
        i += 1
    return dim


def _undimmed(line: str) -> str:
    """``line``'s text without escapes and without anything drawn dim.

    >>> _undimmed('\\x1b[39m❯ \\x1b[2mTry this\\x1b[0m')
    '❯ '
    >>> _undimmed('\\x1b[38;2;153;153;153m❯ \\x1b[39mplease land it')
    '❯ please land it'
    >>> _undimmed('\\x1b[2;38;5;246mdim\\x1b[22m plain')
    ' plain'
    """
    line = _OSC.sub("", line)
    out, dim, at = [], False, 0
    for m in _CSI.finditer(line):
        if not dim:
            out.append(line[at : m.start()])
        at = m.end()
        if m.group(2) == "m":
            dim = _dim_after(m.group(1), dim)
    if not dim:
        out.append(line[at:])
    return "".join(out)


def unsent_text(pane: str) -> str | None:
    """The text typed in the prompt box at the bottom of ``pane`` (captured with
    escapes); ``""`` when it is empty or shows only a dim suggestion; ``None`` when the
    bottom pair of rules holds no ``❯`` prompt, or there is none.

    >>> rule = '\\x1b[38;5;244m' + '─' * 20 + '\\x1b[39m'
    >>> unsent_text('\\n'.join([rule, '❯\\xa0\\x1b[2mTry "fix"\\x1b[0m', rule, 'footer']))
    ''
    >>> unsent_text('\\n'.join([rule, '❯ please land', '  it now', rule]))
    'please land\\nit now'
    >>> unsent_text('no box here') is None
    True
    """
    lines = pane.splitlines()
    rules = [i for i, line in enumerate(lines) if _RULE.match(_strip(line))]
    if len(rules) < 2:
        return None
    box = lines[rules[-2] + 1 : rules[-1]]
    if not box or not _strip(box[0]).lstrip().startswith(PROMPT_MARK):
        return None
    first = _undimmed(box[0]).lstrip().removeprefix(PROMPT_MARK)
    text = [first.strip(), *(_undimmed(line).strip() for line in box[1:])]
    return "\n".join(t for t in text if t)


def tmux_binary() -> str | None:
    """Where tmux is: on ``PATH``, else in :data:`TMUX_PLACES`; ``None`` when nowhere."""
    found = shutil.which("tmux")
    if found:
        return found
    return next((p for p in TMUX_PLACES if os.access(p, os.X_OK)), None)


def _run(argv: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(argv), capture_output=True, text=True, check=False, timeout=TMUX_TIMEOUT_S
    )


def dflt_tmux(*args: str) -> str | None:
    """``tmux args`` on stdout; ``None`` when there is no tmux or no server. Raises
    :class:`OSError` for any other failure, so the caller keeps rather than guesses."""
    binary = tmux_binary()
    if binary is None:
        return None
    try:
        done = _run([binary, *args])
    except subprocess.TimeoutExpired as exc:
        raise OSError(f"tmux {args[0]} timed out") from exc
    if done.returncode == 0:
        return done.stdout
    said = (done.stderr or "").strip()
    if any(s in said.lower() for s in _NO_SERVER):
        return None
    raise OSError(f"tmux {args[0]} failed: {said[:160]}")


def panes(*, tmux: Callable[..., str | None] = dflt_tmux) -> dict[str, tuple[str, int]]:
    """Every tmux pane on this machine, by its tty's name (``ttys012``, ``pts/3``):
    ``(pane id, pane process id)``."""
    out = tmux("list-panes", "-a", "-F", "#{pane_tty} #{pane_id} #{pane_pid}") or ""
    found = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[2].isdigit():
            found[parts[0].removeprefix("/dev/")] = (parts[1], int(parts[2]))
    return found


def terminal_of(pid: int) -> tuple[str, int, int] | None:
    """``(tty, process group, the tty's foreground group)`` of ``pid``, or ``None`` when
    it has no terminal. Raises :class:`OSError` when ``ps`` cannot say."""
    try:
        done = _run(["ps", "-o", "tty=,pgid=,tpgid=", "-p", str(pid)])
    except subprocess.TimeoutExpired as exc:
        raise OSError("ps timed out") from exc
    parts = done.stdout.split()
    if done.returncode or len(parts) != 3:
        raise OSError(f"ps cannot read process {pid}")
    tty, pgid, tpgid = parts
    if tty in ("?", "??", "-") or not pgid.lstrip("-").isdigit():
        return None
    return (
        tty.removeprefix("/dev/"),
        int(pgid),
        int(tpgid) if tpgid.lstrip("-").isdigit() else -1,
    )


def dflt_peek(
    session,
    *,
    memo: MutableMapping | None = None,
    tmux: Callable[..., str | None] = dflt_tmux,
    terminal: Callable[[int], tuple[str, int, int] | None] = terminal_of,
) -> str | None:
    """The session's pane, captured with its escapes; ``None`` when its terminal is not
    a tmux pane (or it is another machine's). Raises :class:`OSError` when the pane is
    there but cannot be read, or the session is not in its foreground."""
    from crowsnest.registry import is_local

    if not is_local(str(getattr(session, "pid_domain", "") or "")):
        return None
    memo = {} if memo is None else memo
    if "panes" not in memo:
        memo["panes"] = panes(tmux=tmux)
    found: dict[str, tuple[str, int]] = memo["panes"]
    if not found:
        return None
    where = terminal(int(session.pid))
    if where is None or where[0] not in found:
        return None
    tty, pgid, foreground = where
    if foreground != pgid:
        raise OSError(f"it is not in the foreground of its pane ({tty})")
    text = tmux("capture-pane", "-p", "-e", "-t", found[tty][0])
    if text is None:
        raise OSError(f"tmux could not capture its pane ({tty})")
    return text
