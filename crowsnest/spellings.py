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

import fnmatch
import itertools
import math
import os
import re
import shlex
from collections.abc import Callable, Iterable, Iterator

__all__ = ["HIDDEN_SPACE", "MAX_SPELLINGS", "long_words", "spellings"]

#: The most ways one command is spelled. Past it a folder would be left out, so
#: :func:`spellings` raises, and a check that raises keeps the session. For a command that
#: surely only looks, the check asks for more (:func:`crowsnest.ownwork.surely_only_looks`).
MAX_SPELLINGS = 64

#: The most files a glob is put in as; past it only its folder is.
MAX_GLOBBED = 64

#: The most folders one step of a glob is followed into.
_MOST_LISTED = 4_096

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
#: A word that a command moves to, or points git at.
_FOLDER_SAID = re.compile(
    r"(?:(?<![\w-])(?:cd|pushd)(?:[ \t]+-[-\w]*(?=[ \t]))*[ \t]|\s-C)[ \t]*"
    r"(?:\"[^\"\n]*\"|'[^'\n]*'|\\.|[^\s;&|()\"'\\])+"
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
    text: str,
    *,
    cwd: str = "",
    may_look: Callable[[str], bool] = lambda folder: True,
    most: int = MAX_SPELLINGS,
    every: bool = False,
) -> list[str]:
    """The other ways to write ``text``, a shell command run in ``cwd``; ``[]`` when they
    say nothing more. ``may_look(folder)`` is asked before a glob is looked up there.
    Raises a ``RuntimeError`` when there are more than ``most``. Of a loop over many values
    those that name no folder are left out, but with ``every``, where two such loops raise.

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
    for said in _with_values(text, cwd, may_look, most, every):
        said = _cds_alone(said)
        said = _SPACED.sub(lambda m: _hidden(m.group(1) or m.group(2)), said)
        said = _ESCAPED_SPACE.sub(HIDDEN_SPACE, said)
        said = _globs_named(said, cwd, may_look)
        if said != text:
            out[said] = None
    return list(out)


#: The most words :func:`long_words` writes out for one command.
MAX_LONG_WORDS = 20_000


def long_words(
    text: str,
    parts: Iterable[str],
    *,
    cwd: str = "",
    may_look: Callable[[str], bool] = lambda folder: True,
) -> list[str]:
    """Each word of ``parts``, pieces of the command ``text``, that a name with more than
    :data:`MAX_SPELLINGS` values is a part of, once per value: :func:`spellings` puts in
    only the values that name a folder, and ``fix-$n`` may be a branch for each of them.

    >>> text = "for n in " + " ".join(map(str, range(70))) + "; do git branch fix-$n; done"
    >>> words = long_words(text, [text])
    >>> len(words), words[-1]
    (70, 'fix-69')
    """
    if "$" not in text:
        return []
    text = text.replace("\\\n", " ")
    given = _given(text, cwd, may_look)
    out: dict[str, None] = {}
    for name, values in given.items():
        if len(values) <= MAX_SPELLINGS:
            continue
        words = {w for part in parts for w in _words_with(name, part)}
        if len(out) + len(words) * len(values) > MAX_LONG_WORDS:
            raise RuntimeError(f"one command says more than {MAX_LONG_WORDS} words")
        out |= {_put_in(word, {name: v}): None for word in words for v in values}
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
        if ("'" in to or '"' in to) and "$(" not in to and "`" not in to:
            to = _hidden(_unquoted(to))  # `"$B"/b` is one word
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


def _each_with_each(text: str, given: dict, long: dict) -> None:
    """Raises where :func:`_filled` would put the values of two names in side by side and not
    each with each: two long loops, others with too many ways between them, or a name with
    several values of which one holds the long one's."""
    used = {a or b for a, b in _USED.findall(text)}
    ways = math.prod(len(values) for name, values in given.items() if name in used)
    held = any(
        len(values) > 1 and any(long.keys() & {a or b for a, b in _USED.findall(v)})
        for values in given.values()
        for v in values
    )
    if len(long) > 1 or ways > MAX_SPELLINGS or held:
        raise RuntimeError("one command has a long loop and others that depend on it")


def _with_values(text: str, cwd: str, may_look, most: int, every: bool) -> Iterator[str]:
    """``text`` once per way to put in the values its variables are given in it."""
    given = _given(text, cwd, may_look) if "$" in text else {}
    long = {name: values for name, values in given.items() if len(values) > MAX_SPELLINGS}
    given = {name: values for name, values in given.items() if name not in long}
    # a value that holds a name itself: `BASE=/x`, then `R=$BASE/b`
    for _ in range(len(given)):
        fuller = {name: _full(given[name], given, name) for name in given}
        if fuller == given:
            break
        given = fuller
    if not long:
        yield from _filled(text, given)
        return
    if every:
        _each_with_each(text, given, long)
    long = {name: _full(values, given, name) for name, values in long.items()}
    ways = 0
    # the others first, so that each word a long list is used in stands there in full
    for said in _filled(text, given):
        kept = {
            n: v if every else _that_matter(n, v, said, cwd, may_look)
            for n, v in long.items()
        }
        for one in _filled(said, kept, most):
            ways += 1
            if ways > most:
                raise RuntimeError(f"one command says more than {most} things")
            yield one


def _full(values: list[str], given: dict[str, list[str]], name: str) -> list[str]:
    others = {k: v for k, v in given.items() if k != name}
    return list(
        dict.fromkeys(said for value in values for said in _filled(value, others))
    )


#: What ends a word, and how far around a name its word is looked for.
_WORD_END = frozenset(" \t\n;&|()<>`=")
_WORD_REACH = 1_000


def _words_with(name: str, text: str) -> list[str]:
    """The words of ``text`` that ``$name`` is a part of, and the quoted texts it is in,
    without their quotes.

    >>> _words_with("r", 'cp a "my dir/$r" && ls /x/${r}/"b c"')
    ['dir/$r', 'my dir/$r', '/x/${r}/b']
    """
    out: dict[str, None] = {}
    for used in re.finditer(rf"\$(?:{name}\b|\{{{name}\}})", text):
        low, high = max(0, used.start() - _WORD_REACH), used.end() + _WORD_REACH
        start, end = used.span()
        while start > low and text[start - 1] not in _WORD_END:
            start -= 1
        while end < min(high, len(text)) and text[end] not in _WORD_END:
            end += 1
        out[_unquoted(text[start:end]).replace('"', "").replace("'", "")] = None
        line = text.rfind("\n", 0, used.start()) + 1
        for quote in "\"'":
            if text.count(quote, line, used.start()) % 2 == 0:
                continue  # none is open here
            opened = text.rfind(quote, low, used.start())
            closed = text.find(quote, used.end(), high)
            if -1 not in (opened, closed) and "\n" not in text[opened:closed]:
                out[text[opened + 1 : closed]] = None
    return list(out)


def _that_matter(
    name: str, values: list[str], text: str, cwd: str, may_look
) -> list[str]:
    """The values of a long loop that change which folder is read: all of them where the
    name stands in a ``cd``, else those that make a word a folder, or a path in a checkout
    or in a folder that is gone (``repos/o/r/issues/$n``, ``echo $n`` and
    ``> /tmp/$n.json`` are no such words)."""
    used = re.compile(rf"\$(?:{name}\b|\{{{name}\}})")
    if any(used.search(m.group(0)) for m in _FOLDER_SAID.finditer(text)):
        return values
    bases, here, lost = [cwd], cwd, False
    for said in _CD_SAID.finditer(text):
        to = _unquoted(said.group(1))
        lost = lost or "$" in to or "`" in to
        bases += [os.path.join(cwd, to), here := os.path.join(here, to)]
    bases = list(dict.fromkeys(bases))
    words = [w for w in _words_with(name, text) if "://" not in w]
    known: dict[str, bool] = {}

    def is_reached(folder: str) -> bool:
        """Is it, or was it, in a checkout?"""
        if folder not in known:
            known[folder] = may_look(folder) and (
                not os.path.isdir(folder) or _in_a_checkout(folder)
            )
        return known[folder]

    def matters(value: str) -> bool:
        for word in words:
            said = os.path.expanduser(_put_in(word, {name: value}))
            if "/" in said and ("$" in said or (lost and not os.path.isabs(said))):
                return True
            if os.path.isabs(said) and is_reached(os.path.dirname(said)):
                return True
            for base in bases:
                path = os.path.join(base, said)
                above = os.path.dirname(path)
                if not may_look(above) or not os.path.isdir(above):
                    continue
                if ("/" in said and is_reached(above)) or os.path.isdir(path):
                    return True
        return False

    return [value for value in values if matters(value)] or values[:1]


def _in_a_checkout(folder: str) -> bool:
    here = os.path.abspath(folder)
    while not os.path.lexists(os.path.join(here, ".git")):
        if here == (here := os.path.dirname(here)):
            return False
    return True


def _filled(
    text: str, given: dict[str, list[str]], most: int = MAX_SPELLINGS
) -> Iterator[str]:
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
        long = max(len(given[n]) for n in names)
        if long > most:
            raise RuntimeError(f"one command loops over more than {most} values")
        rows = (tuple(given[n][i % len(given[n])] for n in names) for i in range(long))
    for row in rows:
        yield _put_in(text, dict(zip(names, row)))


# ------------------------------------------------------------------------------ globs


def _braced(word: str) -> list[str]:
    """``word`` with its brace lists written out: ``/b/{a,c}.py`` is two words."""
    words = [word]
    while _BRACES.search(words[0]) and len(words) < MAX_GLOBBED:
        words = _one_list_out(words)
    return words


def every_braced(word: str) -> list[str]:
    """:func:`_braced`, each list of ``word`` written out. Raises where they are more than
    :data:`_MOST_LISTED`: none is left out in silence.

    >>> every_braced("/w/{a,b}/{c,d}.py")
    ['/w/a/c.py', '/w/a/d.py', '/w/b/c.py', '/w/b/d.py']
    """
    words = [word]
    while found := _BRACES.search(words[0]):
        if len(words) * (found.group(1).count(",") + 1) > _MOST_LISTED:
            raise RuntimeError(f"one command names more than {_MOST_LISTED} paths")
        words = _one_list_out(words)
    return words


def _one_list_out(words: list[str]) -> list[str]:
    return [
        w[: m.start()] + one + w[m.end() :]
        for w in words
        if (m := _BRACES.search(w))
        for one in m.group(1).split(",")
    ]


def _looked_up(word: str, cwd: str, may_look) -> list[str] | None:
    """The paths the glob ``word`` names now; ``None`` when that is not asked."""
    path = os.path.join(cwd, os.path.expanduser(word))
    if "**" in word or not os.path.isabs(path):
        return None
    found = [""]
    for step in path.split("/")[1:]:  # each folder is asked about before it is listed
        if not _IS_GLOB.search(step):
            found = [f"{folder}/{step}" for folder in found]
            continue
        inside: list[str] = []
        for folder in filter(may_look, (f or "/" for f in found)):
            try:
                names = fnmatch.filter(os.listdir(folder), step)
            except (OSError, ValueError, re.error):
                continue
            shown = [n for n in names if step[0] == "." or n[0] != "."]
            inside += [f"{folder.rstrip('/')}/{n}" for n in shown]
        if len(inside) > _MOST_LISTED:
            return None
        found = inside
    there = [p for p in found if may_look(os.path.dirname(p)) and os.path.lexists(p)]
    return sorted(there) if len(there) <= MAX_GLOBBED else None


def _globs_named(text: str, cwd: str, may_look) -> str:
    """``text`` with each bare word that is a glob or a brace list over a folder put as
    that folder and the paths it names there now."""
    if not _IS_GLOB.search(text) and "{" not in text:
        return text

    def named(found: re.Match) -> str:
        word = found.group(0)
        if word[0] in "\"'" or "/" not in word or "://" in word:
            return word
        if "$" in word:  # what it names is not known, but for the lists beside the name
            return " ".join(every_braced(word)) if _BRACES.search(word) else word
        if not _IS_GLOB.search(word) and not _BRACES.search(word):
            return word
        out: dict[str, None] = {}
        for one in every_braced(word):
            if at := _IS_GLOB.search(one):
                out[one[: at.start()].rpartition("/")[0] or "/"] = None
                paths = _looked_up(one, cwd, may_look) or ()
                out.update(dict.fromkeys(map(_hidden, paths)))
            else:
                out[one] = None
        return " ".join(out)

    return _WORD_OR_QUOTED.sub(named, text)
