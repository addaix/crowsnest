"""Refuse a shell command that would stop on a question nobody is there to answer.

Claude Code reads a Bash command before it runs it. One it cannot follow the way the shell
will, it holds and asks a person about, in any permission mode when a removal may be in it.
A session that works alone then waits until somebody looks. This ``PreToolUse`` hook (kind
:data:`KIND`) says no at once instead, to the session: it writes the steps to a script and
goes on. The person is asked nothing more than before.

What is refused (:data:`RULES`), each by its name:

``zsh``
    an expansion only zsh knows: ``${(f)x}``, a glob with a qualifier, ``*(N)``.
``sed``
    ``sed -i`` whose script escapes something (``\\"``, ``\\.``, ``\\/``), in a command that
    does more than that.
``heredoc``
    a heredoc with more commands after it, in a command that also removes a file or edits
    one in place.
``rm``
    ``rm`` on a variable that may be empty. One the command itself gives a value, or guards
    (``${dir:?}``), is not.
``any-heredoc``
    every heredoc with more commands after it. Allowed unless the config says otherwise:
    most of them run without a question, and many sessions write that way all day.

Text in quotes and in a heredoc's body is no command, so a script or a message that holds
one of these passes. The refusal leaves room for a wrong yes: it costs the session one more
step, where a missed one can cost hours.

It is nobody's by default, since it also reads what a person's own session runs.
``[plain_commands] sessions`` in the config file turns it on: ``"spawned"`` for the sessions
crowsnest started, ``"all"`` for every one. No payload says whether somebody is there (a
person may use any permission mode, and may open a session crowsnest started), so
"spawned" is the nearest thing to it that is recorded: the ids of the sessions crowsnest
started or resumed. One whose id changed since (``/clear``) is refused nothing. ``allow`` names the rules to leave out
(:data:`DFLT_ALLOWED`); ``allow = []`` leaves none out.

The hook runs before every Bash command, so :data:`PREFILTER` keeps Python out of those
that hold none of the marks. A failure lets the command through.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable, Collection, Mapping

from crowsnest.config import PlainCommandSettings, plain_command_settings
from crowsnest.lineage import spawned_sessions
from crowsnest.ownwork import _heredoc_ends, split_parts, without_heredocs

__all__ = [
    "DFLT_ALLOWED",
    "KIND",
    "PREFILTER",
    "RULES",
    "handle",
    "refused",
    "why_not_plain",
]

#: The hook kind this module answers (``crowsnest hook plain-command``).
KIND = "plain-command"

#: The registered command: POSIX shell that starts crowsnest only for a command that holds
#: a mark of :data:`RULES`. The payload is JSON: ``<`` and ``$`` are as typed, and a line
#: break or a tab before a name is ``\\n`` or ``\\t``. One mark at a time: a pattern of
#: several takes dash seconds on a long command.
PREFILTER = (
    'in=$(cat); m=; case "$in" in'
    " *'<<'*|*'${'[\\(=~^]*|*'*('*|*'?('*|*']('*) m=1;;"
    ' *[!a-mo-su-zA-Z0-9_]sed[!a-zA-Z0-9_]*) case "$in" in'
    " *-i*|*-[a-zA-Z]i*|*-[a-zA-Z][a-zA-Z]i*|*--in-place*) m=1;; esac;; esac;"
    ' case "$in" in *[!a-mo-su-zA-Z0-9_]rm[!a-zA-Z0-9_]*)'
    " case \"$in\" in *'$'*) m=1;; esac;; esac;"
    f' [ -z "$m" ] || printf \'%s\' "$in" | crowsnest hook {KIND}'
)

_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", re.DOTALL)
_SINGLE_QUOTED = re.compile(r"\"(?:\\.|[^\"\\])*\"|('[^']*')", re.DOTALL)
_ZSH_FLAGS = re.compile(r"\$\{(?:\([^)\s]{1,60}\)|[=~^]+\w)")
_ZSH_QUALIFIER = re.compile(
    r"[*\]?]\((?![0-9+-]+\))[.N/@=*oOLmhkwMDnU0-9\[\],+-]{1,60}\)"
)
_SUM = re.compile(r"\(\((?:[^()]|\([^()]*\))*\)\)")  # 5*(10-3) is no pattern
_COMMENT_LINE = re.compile(r"^[ \t]*#.*$", re.MULTILINE)
_GIT_CLEAN = re.compile(r"git(?: -[Cc] \S+)* clean\b")
_SED_IN_PLACE = re.compile(r"(?:-[a-zA-Z]*i|--in-place)")
_ASSIGNED = re.compile(
    r"(?:^|[\s;&|(])([A-Za-z_]\w*)=(\"[^\"]*\"|\$\([^()]*\)|(?:\$\{[^}]*\}|[^\s;&|()])*)"
)
#: What a value may be made of and still be empty, but for ``mktemp``, which names a file.
_MAY_BE_EMPTY = re.compile(r"\$\((?!\s*mktemp\b)[^()]*\)|`[^`]*`|\$\{\w+\}|\$\w+|['\"]")
#: The names a loop, a ``read`` or a test for something not empty gives a value.
_LOOPED = re.compile(
    r"\bfor\s+([A-Za-z_]\w*)\s+in\s+(?![\s;]|\"\$\w)|\bread\s+(?:-r\s+)?([A-Za-z_]\w*)"
    r"|\s-n\s+\"?\$\{?([A-Za-z_]\w*)"
)
_VARIABLE = re.compile(r"\$(?:([A-Za-z_]\w*|[@*0-9])|\{([A-Za-z_]\w*|[@*0-9])([^}]*)\})")
_PREFIX = re.compile(
    r"\s*(?:(?:then|do|else|if|while|until|time|env|nohup|command|sudo(?:\s+-\S+)*"
    r"|timeout\s+\S+|case\s+\S+\s+in|!|\{|\()\s+|\w+=[\"']?\$\(\s*"
    r"|\w+=(?![\"']?\$\()\S*\s+|[^\s()'\"=]+\)\s+|\()*"
)


def _code(command: str) -> str:
    """``command`` without heredoc bodies and lines that are a comment, whose quotes are
    none, each continued line as one."""
    whole = without_heredocs(command.replace("\\\n", " "))
    return _COMMENT_LINE.sub("", whole)


def _zsh(command: str) -> bool:
    """
    >>> _zsh('for x in ${(f)list}; do echo $x; done'), _zsh('ls *.log(N)'), _zsh('ls *(.)')
    (True, False, True)
    >>> _zsh("grep '${(f)x}' notes.md"), _zsh('case $x in a*) echo;; esac')
    (False, False)
    """
    code = _SUM.sub("0", _code(command))
    in_double = _SINGLE_QUOTED.sub(lambda m: "''" if m[1] else m[0], code)
    return bool(
        _ZSH_FLAGS.search(in_double) or _ZSH_QUALIFIER.search(_QUOTED.sub("''", code))
    )


def _words(part: str) -> list[str]:
    try:
        return shlex.split(part, posix=False)
    except ValueError:
        return part.split()


def _calls(command: str, name: str) -> list[list[str]]:
    """The words of each part of ``command`` that runs ``name``, quotes kept, from its name on.

    >>> _calls('cd a && sudo rm -r "$x"; echo rm', 'rm')
    [['rm', '-r', '"$x"']]
    """
    found = []
    for part in split_parts(_code(command)):
        words = _words(part[_PREFIX.match(part).end() :])
        if words and words[0].rsplit("/", 1)[-1] == name:
            found.append(words)
    return found


def _sed(command: str) -> bool:
    """
    >>> _sed(r"sed -i 's/\\"a\\"/b/' f.html && git diff"), _sed("sed -i 's/a/b/' f && git diff")
    (True, False)
    >>> _sed(r"sed -i 's/a\\.b/c/' f"), _sed(r"sed -n 's/a\\.b/c/p' f && ls")
    (False, False)
    """
    if len([p for p in split_parts(_code(command)) if p.strip()]) < 2:
        return False
    return any(
        any(_SED_IN_PLACE.match(w) for w in words)
        and any(re.search(r"\\\S", w) for w in words)
        for words in _calls(command, "sed")
    )


def _heredoc(command: str) -> bool:
    """
    >>> _heredoc("cat > n.md <<'E'\\nhello\\nE\\ngit add n.md"), _heredoc("cat > n.md <<'E'\\nhello\\nE\\n")
    (True, False)
    >>> _heredoc("git commit -F - <<'E' && git push\\nwords\\nE"), _heredoc('wc <<< "$x"; ls')
    (True, False)
    """
    ends: list = []
    opened = False
    for line in command.split("\n"):
        if ends:
            word, tabs, *_ = ends[0]
            if (line.lstrip("\t") if tabs else line) == word:
                ends.pop(0)
            continue
        if opened and line.strip() not in ("", ")", ')"') and line.strip()[0] != "#":
            return True
        ends = list(_heredoc_ends(line))
        if ends:
            opened = True
            if len(split_parts(line[line.index("<<") :])) > 1:
                return True
    return False


def _changes_in_place(command: str) -> bool:
    """
    >>> [_changes_in_place(c) for c in ("rm a", "sed -i s/a/b/ f", "find . -delete", "ls; cat rm")]
    [True, True, True, False]
    """
    return bool(
        any(_calls(command, name) for name in ("rm", "rmdir", "unlink"))
        or any(_SED_IN_PLACE.match(w) for words in _calls(command, "sed") for w in words)
        or any("-delete" in words for words in _calls(command, "find"))
        or any(_GIT_CLEAN.match(" ".join(words)) for words in _calls(command, "git"))
    )


def _given(code: str) -> set[str]:
    """The names ``code`` gives a value that is not empty.

    >>> sorted(_given('A=x; B=$HOME/y; C=$(cat f); D=$(mktemp -d); E=; for f in a b; do :; done'))
    ['A', 'B', 'D', 'HOME', 'PWD', 'f']
    """
    given = {m[1] for m in _ASSIGNED.finditer(code) if _MAY_BE_EMPTY.sub("", m[2])}
    given |= {m[1] or m[2] or m[3] for m in _LOOPED.finditer(code)}
    return given | {"HOME", "PWD"}


def _rm(command: str) -> bool:
    """
    >>> _rm('rm -rf "$DIR"/build'), _rm('rm -rf ${DIR:?}/build'), _rm('rm -rf build')
    (True, False, False)
    >>> _rm('D=/tmp/x; rm -rf "$D"'), _rm('for f in a b; do rm "$f"; done')
    (False, False)
    >>> _rm("git commit -m 'rm $x'"), _rm("ssh host 'rm $x'"), _rm("rm '$x'")
    (False, False, False)
    """
    known = _given(_code(command))
    for words in _calls(command, "rm"):
        for word in words[1:]:
            for found in _VARIABLE.finditer(re.sub(r"'[^']*'", "", word)):
                guarded = (found[3] or "").startswith((":?", "?", ":-", "-"))
                if not guarded and (found[1] or found[2]) not in known:
                    return True
    return False


#: Each rule: its name, what finds it, and what the refusal calls it.
RULES = {
    "zsh": (_zsh, "an expansion only zsh knows"),
    "sed": (_sed, "`sed -i` with escapes among other commands"),
    "heredoc": (
        lambda command: _heredoc(command) and _changes_in_place(command),
        "a heredoc with more commands after it, and a removal or an edit in place",
    ),
    "rm": (_rm, "`rm` on a variable that may be empty (guard it: `${dir:?}`)"),
    "any-heredoc": (_heredoc, "a heredoc with more commands after it"),
}

#: The rules left out where the config file says nothing.
DFLT_ALLOWED = PlainCommandSettings().allow


def refused(command: str, *, allow: Collection[str] = DFLT_ALLOWED) -> list[str]:
    """The names of the rules ``command`` breaks.

    >>> refused("git status && ls -la | head"), refused('rm -rf "$OUT"')
    ([], ['rm'])
    >>> refused('rm -rf "$OUT"', allow=['rm'])
    []
    >>> note = "cat > n.md <<'E'\\nhello\\nE\\ngit add n.md"
    >>> refused(note), refused(note + " && rm old.md"), refused(note, allow=[])
    ([], ['heredoc'], ['any-heredoc'])
    """
    found = [n for n, (finds, _) in RULES.items() if n not in allow and finds(command)]
    return [n for n in found if n != "any-heredoc" or "heredoc" not in found]


def why_not_plain(names: Collection[str]) -> str:
    """What the session reads.

    >>> print(why_not_plain(['heredoc']))
    Not run: a heredoc with more commands after it, and a removal or an edit in place. Claude Code may hold such a command for a person, and nobody may be there. Write the steps to a script in your scratchpad (the Write tool), then run `bash that-script.sh`.
    """
    found = "; ".join(RULES[name][1] for name in names)
    return (
        f"Not run: {found}. Claude Code may hold such a command for a person, and nobody "
        "may be there. Write the steps to a script in your scratchpad (the Write tool), "
        "then run `bash that-script.sh`."
    )


def handle(
    payload: Mapping,
    *,
    settings: PlainCommandSettings | None = None,
    spawned: Callable[[], Collection[str]] = spawned_sessions,
) -> str:
    """The refusal of the Bash call ``payload`` describes, or ``""`` where it may run.

    >>> call = {"tool_name": "Bash", "tool_input": {"command": 'rm "$X"'}, "session_id": "s"}
    >>> handle(call, settings=PlainCommandSettings())
    ''
    >>> on = PlainCommandSettings(sessions="spawned")
    >>> handle(call, settings=on, spawned=lambda: {"t"})
    ''
    >>> handle(call, settings=on, spawned=lambda: {"s"})[:9]
    'Not run: '
    """
    given = payload.get("tool_input")
    command = given.get("command") if isinstance(given, Mapping) else None
    if payload.get("tool_name") != "Bash" or not isinstance(command, str):
        return ""
    settings = plain_command_settings() if settings is None else settings
    if settings.sessions == "none":
        return ""
    names = refused(command, allow=settings.allow)
    if not names:
        return ""
    if settings.sessions == "spawned" and payload.get("session_id") not in spawned():
        return ""
    return why_not_plain(names)
