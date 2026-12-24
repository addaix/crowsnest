"""The same shell command, spelled so that the folders it reached can be read off it.

:mod:`crowsnest.ownwork` reads a session's shell commands line by line, and takes a word
for a path only when it stands there in full. ``R=/x/b`` on one line and ``sed -i ... $R/a``
on the next, a ``for`` loop over checkouts, ``(cd /x/b`` or ``pushd /x/b`` say as much to
a shell and nothing to that reader. :func:`spellings` gives the other ways to write a
command that say it: each variable put in, once per value it is given in the command, each
``cd`` on its own, each glob as the files it names. Nothing is run; what only running the
command would tell (``$(...)``, ``read``, an environment variable) stays as it was.

The caller judges the command as it was written *and* each spelling, so a spelling that is
wrong (a value taken too late, a ``cd`` whose subshell has ended) can only add a folder.
"""

from __future__ import annotations

import glob
import itertools
import os
import re
import shlex
from collections.abc import Callable, Iterable, Iterator

__all__ = ["HIDDEN_SPACE", "MAX_SPELLINGS", "spellings"]

#: The most ways one command is spelled. Past it a folder would be left out, so
#: :func:`spellings` raises, and a check that raises keeps the session.
MAX_SPELLINGS = 64

#: The most files a glob is put in as; past it only its folder is.
MAX_GLOBBED = 64

#: Stands for a space inside a path, so that the path stays one word: a private-use
#: character no path holds. Whoever makes a path of a word puts the space back.
HIDDEN_SPACE = "\ue000"

_VALUE = r"(?:\"[^\"\n]*\"|'[^'\n]*'|\\.|[^\s;&|()\"'\\`<>])*"

#: ``NAME=value`` where a command may stand, after ``export`` and its like too.
_ASSIGNED = re.compile(
    r"(?:^|[;&|({\n]|\b(?:do|then|else)\s|\b(?:export|local|readonly|declare|typeset)\s)"
    rf"[ \t]*(?:-\w+[ \t]+)?([A-Za-z_]\w*)=({_VALUE})(?=[\s;&|)]|$)"
)
_LOOP = re.compile(r"\bfor[ \t]+([A-Za-z_]\w*)[ \t]+in[ \t]+([^;\n]*)")
_USED = re.compile(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})")

#: What may stand before a ``cd`` on its part of a line: a group, a branch, a loop.
_OPENED_CD = re.compile(
    r"(?m)(^|[;&|])(?:[ \t]*(?:[({!]|(?:if|then|else|elif|do|while|until|time|command"
    r"|builtin)(?=[ \t])))+[ \t]*(?=(?:cd|pushd)[ \t])"
)
#: A ``cd`` or ``pushd`` with its options, its folder, and what may trail it unread: a
#: redirect that writes nothing, a comment.
_CD_SAID = re.compile(
    r"(?m)(?<![\w-])(?:cd|pushd)(?:[ \t]+-(?:-|[LPe]+|n)(?=[ \t]))*[ \t]+"
    r"((?:\"[^\"\n]*\"|'[^'\n]*'|\\.|[^\s;&|()\"'\\#])+)"
    r"((?:[ \t]*(?:\d|&)?>{1,2}[ \t]*(?:&\d|/dev/null))*)([ \t]+\#[^\n]*)?"
)
_POPD = re.compile(r"(?<![\w-])popd(?![\w-])")

#: A quoted or escaped path with a space in it.
_SPACED = re.compile(
    r"\"((?:~|\.{0,2})/[^\"'`$\n]*[ ][^\"'`$\n]*)\"|'((?:~|\.{0,2})/[^\"'\n]*[ ][^\"'\n]*)'"
)
_ESCAPED_SPACE = re.compile(r"(?<=[^\s\\])\\ (?=\S)")

#: A bare word, or a quoted text, which holds no glob.
_WORD_OR_QUOTED = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'|[^\s'\"`;|&()<>=]+")
_BRACES = re.compile(r"\{([^{}\s]*,[^{}\s]*)\}")
_IS_GLOB = re.compile(r"[*?\[]")


def spellings(
    text: str, *, cwd: str = "", may_look: Callable[[str], bool] = lambda folder: True
) -> list[str]:
    """The other ways to write ``text``, a shell command run in ``cwd``; ``[]`` when they
    say nothing more. ``may_look(folder)`` is asked before a glob is looked up there.

    >>> spellings("R=/x/b\\nsed -i s/1/2/ $R/a.py")
    ['R=/x/b\\nsed -i s/1/2/ /x/b/a.py']
    >>> spellings("for r in a b; do\\n  cd /x/$r && git commit -am y\\ndone")[1]
    'for r in a b; do\\n  cd /x/b && git commit -am y\\ndone'
    >>> spellings("(cd /x/b  # the other one\\ngit stash)")
    [' cd /x/b\\ngit stash)']
    >>> spellings("pushd /x/b >/dev/null\\ngit stash\\npopd")
    ['cd /x/b\\ngit stash\\ncd -']
    >>> spellings("cd /x/b && git status"), spellings("cd $(mktemp -d) && make")
    ([], [])
    """
    text = text.replace("\\\n", " ")
    out: dict[str, None] = {}
    for said in _with_values(text, cwd, may_look):
        said = _cds_alone(said)
        said = _SPACED.sub(lambda m: _hidden(m.group(1) or m.group(2)), said)
        said = _ESCAPED_SPACE.sub(HIDDEN_SPACE, said)
        said = _globs_named(said, cwd, may_look)
        if said != text:
            out[said] = None
    return list(out)


def _hidden(path: str) -> str:
    return path.replace(" ", HIDDEN_SPACE)


def _cds_alone(text: str) -> str:
    """``text`` with each ``cd`` as a part of its own that only changes folder."""
    if "cd" not in text and "pushd" not in text and "popd" not in text:
        return text
    text = _OPENED_CD.sub(lambda m: m.group(1) + " ", text)

    def plain(found: re.Match) -> str:
        to = found.group(1)
        if " " in to and to[0] in "\"'" and to[0] == to[-1] and "$" not in to:
            to = _hidden(to[1:-1])
        return f"cd {to}"

    return _POPD.sub("cd -", _CD_SAID.sub(plain, text))


# ----------------------------------------------------------------------------- values


def _unquoted(word: str) -> str:
    return re.sub(
        r"\"([^\"]*)\"|'([^']*)'|\\(.)", lambda m: "".join(filter(None, m.groups())), word
    )


def _put_in(text: str, values: dict[str, str]) -> str:
    return _USED.sub(lambda m: values.get(m.group(1) or m.group(2), m.group(0)), text)


def _given(text: str, cwd: str, may_look) -> dict[str, list[str]]:
    """Each name the command gives a value that can be read, and those values."""
    given: dict[str, dict[str, None]] = {}
    for name, value in _ASSIGNED.findall(text):
        if cwd and value.strip('"') in ("$(pwd)", "$PWD", "`pwd`"):
            value = cwd
        if "$(" not in value and "`" not in value:
            given.setdefault(name, {})[_unquoted(value)] = None
    for name, words in _LOOP.findall(text):
        if "$(" in words or "`" in words:
            continue
        try:
            listed = shlex.split(words)
        except ValueError:
            continue
        for word in listed:
            for one in _braced(word):
                if _IS_GLOB.search(one) and "$" not in one:
                    for found in _looked_up(one, cwd, may_look) or ():
                        given.setdefault(name, {})[found.rstrip("/")] = None
                else:
                    given.setdefault(name, {})[one] = None
    return {name: list(values) for name, values in given.items()}


def _with_values(text: str, cwd: str, may_look) -> Iterator[str]:
    """``text`` once per way to put in the values its variables are given in it."""
    given = _given(text, cwd, may_look) if "$" in text else {}
    # a value that holds a name itself: `BASE=/x`, then `R=$BASE/b`
    for _ in range(len(given)):
        fuller = {
            name: list(
                dict.fromkeys(
                    said
                    for value in values
                    for said in _filled(
                        value, {k: v for k, v in given.items() if k != name}
                    )
                )
            )
            for name, values in given.items()
        }
        if fuller == given:
            break
        given = fuller
    yield from _filled(text, given)


def _filled(text: str, given: dict[str, list[str]]) -> Iterator[str]:
    used = {a or b for a, b in _USED.findall(text)} & set(given)
    if not used:
        yield text
        return
    names = sorted(used)
    ways = 1
    for name in names:
        ways *= len(given[name])
    if ways <= MAX_SPELLINGS:
        rows: Iterable[tuple[str, ...]] = itertools.product(*(given[n] for n in names))
    else:  # each value of each once, not every pair
        most = max(len(given[n]) for n in names)
        if most > MAX_SPELLINGS:
            raise RuntimeError(f"one command loops over more than {MAX_SPELLINGS} values")
        rows = (tuple(given[n][i % len(given[n])] for n in names) for i in range(most))
    for row in rows:
        yield _put_in(text, dict(zip(names, row)))


# ------------------------------------------------------------------------------ globs


def _braced(word: str) -> list[str]:
    """``word`` with its brace lists written out: ``/b/{a,c}.py`` is two words."""
    words = [word]
    while _BRACES.search(words[0]) and len(words) < MAX_GLOBBED:
        words = [
            w[: m.start()] + one + w[m.end() :]
            for w in words
            if (m := _BRACES.search(w))
            for one in m.group(1).split(",")
        ]
    return words


def _looked_up(word: str, cwd: str, may_look) -> list[str] | None:
    """The paths the glob ``word`` names now; ``None`` when that is not asked."""
    path = os.path.join(cwd, os.path.expanduser(word))
    folder = path[: _IS_GLOB.search(path).start()].rpartition("/")[0] or "/"
    if "**" in word or not os.path.isabs(path) or not may_look(folder):
        return None
    try:
        found = list(itertools.islice(glob.iglob(path), MAX_GLOBBED + 1))
    except (OSError, ValueError, re.error):
        return None
    return sorted(found) if len(found) <= MAX_GLOBBED else None


def _globs_named(text: str, cwd: str, may_look) -> str:
    """``text`` with each bare word that is a glob or a brace list over a folder put as
    that folder and the paths it names there now."""
    if not _IS_GLOB.search(text) and "{" not in text:
        return text

    def named(found: re.Match) -> str:
        word = found.group(0)
        if word[0] in "\"'" or "/" not in word or "$" in word or "://" in word:
            return word
        if not _IS_GLOB.search(word) and not _BRACES.search(word):
            return word
        out: dict[str, None] = {}
        for one in _braced(word):
            if at := _IS_GLOB.search(one):
                out[one[: at.start()].rpartition("/")[0] or "/"] = None
                paths = _looked_up(one, cwd, may_look) or ()
                out.update(dict.fromkeys(map(_hidden, paths)))
            else:
                out[one] = None
        return " ".join(out)

    return _WORD_OR_QUOTED.sub(named, text)
