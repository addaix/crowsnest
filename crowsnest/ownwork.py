"""What work a session made itself, and whether that work has landed (#198).

The reaper used to blame a session for every dirty file and unmerged branch in any
repository it had touched: one leftover in a shared checkout kept 7.5 sessions on
average, so idle, finished sessions could not close. This module attributes work to the
session that made it, from the session's own tool calls (its subagents' included):

* the files its edit tools wrote (``file_path`` / ``notebook_path`` of any tool but a
  read-only one), and the text of its shell commands, never a tool's *result* -- a
  ``git branch -a`` listing other sessions' branches attributes nothing;
* the folders it ran in (each record's ``cwd``).

Then, per checkout it touched (:func:`own_unlanded`):

* an **uncommitted change** counts when its path is one the session's edits wrote, one a
  *writing* shell command names (resolved against the folder it ran in: ``sed -i``, a
  redirect, ``git add``, ``mv``...), or one that changed while a writing command that ran in or
  named a folder holding it was running (a script, a formatter, ``git stash pop``), a
  command nothing is known of included (``./gen.sh``, :func:`may_write`) but only to its
  own result; an untracked or added file, moved or unpacked here, counts by its later ctime too; a
  tracked file modified in place that only its edit tools wrote counts only when the
  file's ``git diff HEAD`` holds a line they added or removed (#641: a shared file keeps
  other sessions' lines after this one's landed);
* a **branch** counts when its name is a word of the session's commands (or the branch of
  a worktree it entered with ``EnterWorktree``);
* a **worktree's HEAD** counts for a linked worktree the session worked in (started in,
  wrote or committed in, or ran a command there that is not a read); for a
  main checkout (shared, left on its last user's branch) only when the session named the
  branch or made commits or edits there; on a default branch, the same, so commits on
  ``main`` it never pushed keep it;
* **commits left on a default branch** checked out nowhere it touched count when no remote
  has them and one was made while a commit-making command of its own ran;
* **commits no command names a holder of** count by the reflogs (:func:`_moves`, #781): on
  a branch whose name a command computed or ``gh pr checkout`` chose, and on a detached
  HEAD it has moved off, when made while a commit-making command of its own ran that
  reached the worktree they were made in; a branch that is gone was let go;
* a **gone worktree** counts only when the session worked there and its HEAD is not
  landed (pruning would lose the commits); any other is what ``git worktree prune`` drops;
* an **operation in progress** (merge, rebase...) counts in any worktree it touched;
* a **stash** counts when the session ran ``git stash`` in one of the repository's
  worktrees and an entry made since it began is still in the stash list (a ``git stash;
  ...; git stash pop`` round trip leaves none, #663).

What it only *looked at* attributes nothing (#663): a read (``git status``, ``git log``,
``ls``, a listing such as ``git branch -a``) in another session's worktree does not make
that worktree's HEAD the session's, and a branch named only in text the session wrote
into a file (the body of a ``cat > report.md <<EOF`` not piped on, into text files only,
:data:`_TEXT_FILE`; an ``echo ... >> notes`` not piped on) is not a branch it made. A
heredoc fed to a shell, piped on, or written to any other file is a script and counts,
and so does an unquoted heredoc's body or an ``echo`` that runs ``$(...)`` or backticks.
``git branch -v`` lists only when no name follows it. A line whose one write is a
redirect writes only its target when the rest is a read or text and runs nothing inside
it; any other writer keeps its whole scope. A command's window for unnamed changes ends
at the next call (or its own result, when that came later: calls made side by side start
together) and, unless it ran in the background or left a job running (a lone
``&`` anywhere, ``nohup``, ...), never runs past :data:`LAST_WINDOW`. The window of one
that went on in the background ends when its notice says it ended (#781), however many
calls came in between. What a text substitutes (``$(...)`` in an unquoted heredoc or a
double-quoted body) runs, and is judged as a line of its own. A stash log that
cannot be read keeps (reftable included), and so does a stash pushed after a ``cd`` or
``-C`` whose folder cannot be read.

A branch or HEAD is *landed* when merged into a remote's default branch, or when its tip is
the head of a merged pull request (a squash merge is never an ancestor of main; GitHub
keeps ``refs/pull/N/head``, so deleting such a ref loses nothing). It is *held* when an
open pull request whose head is that very tip, from this repository (not a fork's
same-named branch), is a draft or states its hold (a body line ``Held: <why>``, or a
title opening ``HELD``; thorwhalen/my_skills#224): the work has a pointer, which is the
outcome the landing rules accept. A branch rebased here and not pushed again is held by
that pull request too, when its own change (from where it leaves the default branch) is
exactly the pull request's own change replayed there (:func:`_same_change`, a tree
compared, never diff text): closing loses nothing. A checkout under an app's data directory
(``~/.local/share``) holds the app's runtime state, not a session's work, and the
uncommitted state of one a package manager keeps (:data:`TOOL_HOMES`: Homebrew, pyenv)
is the tool's; a commit there is still checked.

A command is read as it was written and in its other spellings
(:mod:`crowsnest.spellings`): a variable or a loop's name put in, ``(cd x``, ``pushd x``
and ``cd x # why`` as the ``cd`` they are, a glob as the files it names. Where it moved to
a folder that no spelling shows (``cd "$(...)"``), a change made in a checkout the session
touched, in the seconds that command ran, is taken for its own. A loop over more values
than are put in keeps the session, unless the whole command surely only looks
(:func:`surely_only_looks`). A checkout the session
renamed since (``mv``, ``git worktree move``) is looked at under its new name.

Every doubt keeps: a git call that fails raises (the reaper keeps the session), and a
pull-request lookup that fails reads as "no pull request", so nothing is credited.
"""

from __future__ import annotations

import functools
import itertools
import json
import math
import os
import re
import shlex
import shutil
import stat
import subprocess
import threading
import unicodedata
from collections.abc import (
    Callable,
    Collection,
    Iterable,
    Iterator,
    Mapping,
    MutableMapping,
    Sequence,
)
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from crowsnest import jsonl
from crowsnest.activity import ended_tasks, started_task
from crowsnest.spellings import HIDDEN_SPACE, MAX_SPELLINGS, long_words, spellings

__all__ = [
    "READ_ONLY_TOOLS",
    "WRITE_VERB",
    "OwnWork",
    "data_roots",
    "gh_prs",
    "is_held",
    "own_unlanded",
    "own_work",
    "standing",
    "wrote_words_at",
]

#: Tools whose ``file_path`` is read, never written. Any other tool's counts as a write,
#: which errs toward keeping a session.
READ_ONLY_TOOLS = frozenset({"Read", "Grep", "Glob", "NotebookRead", "LS"})

#: Tools whose input says which text they replaced with which (#641): ``(field of the
#: new text, field of the text it replaced)``, a list of such pairs under ``edits`` for
#: ``MultiEdit``. Any other write is opaque and its file is judged by its path alone:
#: ``Write`` (the text it overwrote is unknown, so a rewrite that only drops lines shows
#: nothing of it) and ``NotebookEdit`` (the file holds the cell as JSON).
LINE_TOOLS = {
    "Edit": ("new_string", "old_string"),
    "MultiEdit": ("new_string", "old_string"),
}


def _lines(text) -> frozenset[str]:
    """The non-blank lines of ``text``, stripped."""
    return frozenset(
        line.strip() for line in str(text or "").splitlines() if line.strip()
    )


#: Quotes an editor or the Edit tool may write for a straight one (#641's review).
_CURLY = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})


def _bare(text: str) -> str:
    """``text`` without whitespace and with curly quotes straight, as :meth:`OwnWork.
    owns_dirt` compares a session's lines with a diff and with HEAD.

    >>> _bare("  msg = \u2018bye\u2019 ")
    "msg='bye'"
    """
    return "".join(str(text).translate(_CURLY).split())


def _indented(text) -> frozenset[str]:
    """The non-blank lines of ``text`` with their indentation kept."""
    return frozenset(
        line.rstrip() for line in str(text or "").splitlines() if line.strip()
    )


class BareText:
    """A file's lines made :func:`_bare`: ``text`` joined by newlines, ``joined`` by
    nothing, made once however many pieces are looked for in it (#698)."""

    def __init__(self, landed: str):
        lines = [_bare(line) for line in landed.splitlines()]
        self.text, self.joined = "\n".join(lines), "".join(lines)


def _landed_in(text: str, piece: str, *, joined: str | None = None) -> bool:
    """Is ``piece`` (made :func:`_bare`) in ``text`` (lines made bare, joined by
    newlines), starting and ending at word boundaries, and possibly wrapped over lines?
    A piece that starts or ends with punctuation (``.filter(x)``) may do so anywhere: it
    follows something in its line. ``joined`` is ``text`` without its newlines, to answer
    a piece that is nowhere without the slower search.

    >>> _landed_in("max_retries=3", "retries=3"), _landed_in("x=1\\nretries=3", "retries=3")
    (False, True)
    >>> _landed_in("result=compute(\\nalpha,\\n)", "result=compute(alpha,)")
    True
    """
    if piece not in (text.replace("\n", "") if joined is None else joined):
        return False
    body = "\n?".join(map(re.escape, piece))
    head = r"(?<!\w)" if re.match(r"\w", piece) else ""
    tail = r"(?!\w)" if re.search(r"\w$", piece) else ""
    return re.search(head + body + tail, text) is not None


def _edit_lines(tool: str, given: Mapping) -> tuple[frozenset, frozenset] | None:
    """``(lines added, lines removed)`` by one call of a :data:`LINE_TOOLS` tool, or
    ``None`` when its input does not say (an unknown tool, an edit that adds no line)."""
    if tool not in LINE_TOOLS:
        return None
    new_key, old_key = LINE_TOOLS[tool]
    pairs = given.get("edits") if tool == "MultiEdit" else [given]
    added: set[str] = set()
    removed: set[str] = set()
    for pair in pairs if isinstance(pairs, list) else ():
        if not isinstance(pair, dict) or not isinstance(pair.get(new_key), str):
            return None
        given_new, given_old = pair[new_key], pair.get(old_key) if old_key else ""
        new, old = _lines(given_new), _lines(given_old)
        if not new - old:
            return None  # a deletion or a reorder: its lines prove nothing
        # a line it re-indented is its change too, though its text is the same
        moved = {line.strip() for line in _indented(given_new) - _indented(given_old)}
        added |= (new - old) | moved
        removed |= old - new
    return (frozenset(added), frozenset(removed)) if added else None


def _up_to(opener: str, *, within: str = r"[^\n]") -> str:
    """``opener`` and anything ``within`` reach up to what follows. It stops at a second
    ``opener``, which would start the same match itself: scanning past it made a long
    line of them quadratic (#694)."""
    return rf"{opener}(?:(?!{opener}){within})*?"


_GIT = _up_to(r"\bgit\b", within=r"[^\n;&|]") + r"\b"

#: What a shell command line that may write files holds. A read (``cat``, ``rg``, ``sed
#: -n``) attributes nothing. Broad on purpose: a write is attributed only to paths the
#: line names, or that changed while it ran, under a folder the line names or ran in.
#: Asked through :func:`writes`, which leaves out the reads a verb's name slips into.
WRITE_VERB = re.compile(
    _up_to(r"\bsed\b")
    + r"\s(?:-i|--in-place)|"
    + _up_to(r"\bperl\b")
    + r"\s-[a-z]*i|\b(?:truncate|sponge)\s|"
    + _up_to(r"\bdd\b", within=r"[^\n;&|]")
    + r"\sof=|(?<![<>&\d])>{1,2}\s*[^\s&>]|\btee\b|"
    + _GIT
    + r"(?:add|mv|rm|apply|am|commit|checkout|restore|reset|stash|merge|rebase"
    r"|cherry-pick|pull|revert|switch)\b"
    r"|\b(?:mv|cp|rm|touch|patch|mkdir|unzip|tar|ln|install|rsync|xargs)\s|"
    + _up_to(r"\bfind\b")
    + r"-(?:exec|delete)|\b(?:ruff\s+format|black|isort|prettier)\b|"
    + _up_to(r"\bruff\s+check")
    + r"--fix\b|"
    + _up_to(r"\beslint")
    + r"--fix\b"
    r"|\b(?:npm|pnpm|yarn|npx|uv|pip|cargo|make|wads|priv)\b"
    r"|\b(?:python\d*(?:\.\d+)?|node|ruby|bash|sh|zsh)\s"
)

#: A command that makes commits (in the folder it runs in or names).
_COMMITS = re.compile(
    _GIT + r"(?:commit|merge|cherry-pick|am|pull|rebase|revert|reset)\b"
    r"|\bnpm\s+version\b|\bcz\s+(?:commit|bump)\b"
)

#: A branch a command makes, here or on the remote, with its name.
_BRANCH_MADE = re.compile(
    _GIT
    + r"(?:switch\s+(?:-c|-C|--create)|checkout\s+-[bB])\s+['\"]?([\w./-]+)|"
    + _GIT
    + r"push\s[^\n;&|]*?[\w/.-]:(?:refs/heads/)?([\w./-]+)"
)

#: A ``git stash`` that sets work aside (not one that lists, shows or takes it back).
_STASH_PUSH = re.compile(
    _GIT + r"stash\b(?!\s+(?:list|show|apply|pop|drop|branch|clear)\b)"
)

#: Where a shell command line splits into simple commands: ``&&``, ``||``, ``;``, ``|``
#: and line ends. A heredoc's lines split too, and count as acting (they are no read).
_PARTS = re.compile(r"&&|\|\||(?<![&>])&(?![&>])|[;|\n]")


def split_parts(text: str) -> list[str]:
    """``text`` split into simple commands at :data:`_PARTS`, never inside quotes: the
    ``&`` in ``--title "docs & git status"`` is no separator, and splitting there made
    ``git status" --head feat-x`` read as a read (#583 review 3).

    >>> split_parts('git log B && gh pr create --title "a & git status" --head X')
    ['git log B ', ' gh pr create --title "a & git status" --head X']
    """
    return list(_parts_outside_quotes(text))


@functools.lru_cache(maxsize=2**12)
def _parts_outside_quotes(text: str) -> tuple[str, ...]:
    """:func:`split_parts`, once per text: one line is asked about many times over."""
    masked, quote, escaped = [], "", False
    for ch in text:
        if escaped:
            escaped = False
        elif ch == "\\" and quote != "'":
            escaped = True
        elif quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        # a separator inside quotes is masked so the split skips it
        masked.append("\0" if quote and ch in "&|;\n" else ch)
    return tuple(_split_at(text, "".join(masked)))


def _split_at(text: str, plain: str) -> list[str]:
    """``text`` split where ``plain``, as long and with what is quoted masked, separates."""
    out, start = [], 0
    for m in _PARTS.finditer(plain):
        out.append(text[start : m.start()])
        start = m.end()
    out.append(text[start:])
    return out


#: A simple command that only reads: git's readers (``show``, ``log``, ``diff``...),
#: ``gh``'s viewers and plain text readers. A branch it names is read, not worked on.
#: Anything else counts, which errs toward keeping a session.
_READS = re.compile(
    r"\s*(?:\w+=\S*\s+)*(?:"
    r"git(?:\s+(?:-[Cc]\s+[^\s-]\S*|(?!-[Cc]\s)--?\w[\w-]*(?:=\S+)?))*\s+(?:(?:show|log|diff|cat-file|ls-tree"
    r"|ls-files|rev-parse|rev-list|merge-base|blame|shortlog|describe|name-rev|grep"
    r"|status|for-each-ref|show-ref|cherry|range-diff|whatchanged)(?![\w-])"
    # listings that only print (#663): `git branch -a`, `git worktree list`, ...
    r"|worktree\s+list|stash\s+(?:list|show)|reflog(?!\s+(?:delete|expire))(?![\w-])"
    r"|remote(?:\s+(?:-v|show|get-url)(?![\w-]))?(?=[^\S\n]*$)"
    r"|branch(?![^\n]*\s(?:-[a-zA-Z]*[mMcCdDfu]|--(?:move|copy|delete|force|set-upstream"
    r"|unset-upstream|edit-description|track))(?![\w-]))"
    r"(?:(?=[^\S\n]*$)|\s+(?:-v*[arl][arlv]*|--(?:list|all|remotes"
    r"|show-current|contains|merged|no-merged|points-at))(?![\w-])"
    # `-v` lists only when no name follows: `git branch -v feat main` makes feat
    r"|\s+(?:-v+|--verbose)(?=(?:[^\S\n]+(?:--(?:contains|merged|no-merged|points-at)"
    r"(?:=\S+|(?![\w=-])(?:[^\S\n]+[^\s-]\S*)?)|-(?!-(?:contains|merged|no-merged|points-at)"
    r"(?![\w-]))\S*))*[^\S\n]*$)))"
    r"|gh\s+(?:pr|issue|run|repo)\s+(?:view|list|diff|checks|status)(?![\w-])"
    r"|(?:grep|rg|cat|head|tail|wc|sort|uniq|less|ls|stat|du|tree|pwd|realpath"
    r"|basename|dirname|which|date|jq)(?![\w-])"
    r"|find(?![^\n]*\s-(?:exec|execdir|delete|ok|fprint)\w*)(?![\w-])"
    r")(?![^>]*>)"
)

#: A simple command that records what is there and changes no file's content: ``git add``
#: and ``git commit``, with no redirect.
_RECORDS = re.compile(
    r"\s*(?:\w+=\S*\s+)*git(?:\s+(?:-[Cc]\s+[^\s-]\S*|(?!-[Cc]\s)--?\w[\w-]*(?:=\S+)?))*\s+"
    r"(?:add|commit)(?![\w-])(?![^>]*>)"
)


#: A simple command that changes no file of a checkout, though it is no read of one: it
#: waits, prints, moves about, or talks to a service. Everything else that is not a read
#: may write whatever it likes (``./gen.sh``, ``yq -i``, ``go generate``), whether or not
#: :data:`WRITE_VERB` knows its name: see :func:`may_write`.
_HARMLESS = re.compile(
    r"\s*(?:\w+=\S*\s+)*(?:"
    r"(?:sleep|wait|true|false|exit|cd|pushd|popd|export|unset|set|test|\[|\[\[|echo|printf"
    r"|kill|pkill|pgrep|ps|lsof|free|df|uptime|whoami|hostname|uname|type|command\s+-v"
    r"|cut|tr|diff|cmp|comm|paste|column|nl|od|strings|file|readlink|seq"
    r"|read|let|id|nproc|printenv|netstat|egrep|fgrep"
    r"|md5sum|cksum|sha\d*sum|crowsnest|cw|annals|ping|dig|systemctl|journalctl|ssh"
    r"|for|fi|do|done|esac|break|continue|return)(?![\w./-])"
    r"|:(?=\s|$)|\(\([^()]*\)\)|(?:\.|source)\s+\S*bin/activate(?=\s|$)"
    # awk's `-i inplace`, `-o` and `system()`, sed's `-i`, `w file` and `e command` write;
    # a pipe in awk's program or after sed's `s|a|b|` is judged by `_judged_split`
    r"|awk(?![^\n]*(?:\s-[iodp]|\s--(?:include|pretty|dump|profile)|\bsystem\b))(?![\w-])"
    r"|sed(?![^\n]*(?:\s(?:-[a-zA-Z]*i|--in-place)|(?<![A-Za-z])[we]\s|/\w*[we]\s))(?![\w-])"
    r"|curl(?![^\n]*\s(?:-[^\s-]*[oODcK]|--output|--remote-name|--dump-header|--cookie-jar"
    r"|--config))(?![\w-])"
    r"|gh(?!\s+(?:\S+\s+)?(?:checkout|co|clone|sync|fork|download)(?![\w-])"
    r"|[^\n]*\s(?:--clone|--checkout)(?![\w-])"
    # `-c` clones or checks out, but is the comment of `gh pr close`
    r"|(?!\s+pr\s+(?:close|reopen)\s)[^\n]*\s-\w*c(?![\w-]))(?![\w-])"
    r"|docker\s+(?:compose\s+)?(?:ps|images|logs|inspect|info|version|stats|top|port)(?![\w-])"
    r"|tmux\s+(?:capture-pane|list-\w+|ls|has-session|display-message|show-\w+)(?![\w-])"
    r"|git(?:\s+(?:-[Cc]\s+[^\s-]\S*|(?!-[Cc]\s)--?\w[\w-]*(?:=\S+)?))*\s+"
    r"(?:push|fetch|tag|config|branch|remote|ls-remote|gc|prune)(?![\w-])"
    r")(?![^>]*>)"
)

#: A command whose arguments are text and nothing it runs: a separator its quotes hold
#: separates nothing (``grep -E 'a|b'``). Of ``sed`` and ``awk`` only programs that plainly
#: print; every other command (``ssh h 'a && b'``, ``tmux ls \\; new-window x``, ``sed
#: 's|a|b|e'``) is read as if the separator were a real one, which errs toward a write.
_SED_PRINTS = (
    r"(?:[\d,$ ]{0,40}[pdq]|s([|/#])[^'\\|/#\n]{0,400}\1[^'\\|/#\n]{0,400}\1[gpI\d]{0,9})"
)
_TEXT_ARGUMENTS = re.compile(
    r"\s*(?:\w+=\S*\s+)*(?:"
    r"(?:grep|egrep|fgrep|echo|printf|jq|cut|tr|test|\[|\[\[|gh|date)(?![\w./-])"
    r"|rg(?![\w./-])(?![^\n]*--pre)"
    r"|git(?![\w-])"  # one that only reads: anything else is no `_READS` or `_HARMLESS`
    r"|sed(?:\s+-[nEr]+){0,3}\s+'" + _SED_PRINTS + r"(?:;\s?[\d,$ ]{0,40}[pdq]){0,99}'"
    r"(?![^\n]*\s-)(?=\s|$)"
    r"|awk(?![\w-])(?![^\n]*(?:\bgetline\b|\bsystem\b|>|\s-[^Fv\s]|(?<!\|)\|(?!\|)))"
    r")"
)

#: What stands before the command a part runs: a loop's or a branch's keyword (``do
#: ./fix.sh``), an arm of a ``case``, a runner (``env X=1``, ``timeout 60``) and an
#: assignment, which alone runs nothing (``i=0``).
_BEFORE = re.compile(
    r"\s*(?:(?:then|else|elif|do|if|while|until|time|sudo|command)(?=\s|$)|!(?=\s)|\{|\((?!\()"
    r"|case\s[^\n]*?\sin(?=\s|$)|\(?[\w*?.-]+\)(?=\s+\S)"
    r"|env(?=\s|$)(?:\s+(?:-[uC]\s+\S+|-\S+|\w+=\S*))*"
    r"|timeout(?:\s+(?:-[ks]\s+\S+|-(?![ks]\s)\S+))*\s+[\d.]+[smhd]?(?=\s|$)"
    r"|\w+\+?=(?:\"[^\"]*\"|'[^']*'|\\.|[^\s\"'\\])*(?=\s|$))\s*"
)

#: Where a command holds another that runs first: ``$(...)``, a backquote, ``<(...)``.
_SUBSTITUTES = re.compile(r"\$\(|`|[<>]\(")

#: A sum, and a whole innermost substitution with the command it runs.
_SUM = re.compile(r"\$\(\([^()]*\)\)")
_SUBSTITUTED = re.compile(r"[$<>]\(([^()]*)\)|`([^`]*)`")

#: Where what stands in quotes is not told apart, or is run by something further on: quotes
#: inside ``${...}``, a ``$(`` in single quotes, text piped into ``ssh`` or ``sed -f``, a
#: program held in a variable (``awk "$P"``), a function that may be named ``grep``.
_IN_DOUBT = re.compile(
    r"\$\{[^{}\n]{0,400}['\"][^{}\n]{0,400}\}"
    r"|'[^'\n]{0,400}?(?:\$\(|`)[^'\n]{0,400}'|\\\$\("
    r"|\|\s*(?:(?:timeout\s+\S+|env|sudo|nohup)\s+)?(?:ssh\s|sed\s[^\n|;]{0,400}-\w*f)|\b(?:awk|sed)\s[^\n|;'$]{0,400}\$"
    r"|\w\s*\(\)\s*[{(]"
)

#: Without the marks that quote.
_NO_MARKS = str.maketrans("", "", "'\"\\")

#: How deep :func:`may_write` follows substitutions; past it, what is left is judged whole.
_MAX_NESTED = 8


def _unquoted(line: str) -> str | None:
    """``line`` as long as it was, with NUL for what quotes or a backslash hold (the marks
    too) and for a comment; ``None`` where a quote stays open.

    >>> _unquoted("echo 'a > b' > f # it").replace(chr(0), ".")
    'echo ....... > f ....'
    >>> _unquoted("echo 'a > b") is None
    True
    """
    out, quote, escaped, prev, comment = [], "", False, " ", False
    braces = 0  # `${x%% #*}` holds no comment
    for char in line:
        held = True
        if comment and char != "\n":
            pass
        elif escaped:
            escaped, char = False, "\\"
        elif char == "\\" and quote != "'":
            escaped = True
        elif quote:
            quote = "" if char == quote[-1] else quote
        elif char in "'\"":
            quote = "$'" if char == "'" and prev == "$" else char
        elif char == "#" and prev in " \t\n;&|(" and not braces:
            comment = True
        else:
            held = comment = False
            if char == "{" and prev == "$":
                braces += 1
            elif char == "}" and braces:
                braces -= 1
        out.append("\0" if held else char)
        prev = char
    return None if quote or escaped else "".join(out)


def _without_comments(line: str, plain: str) -> str:
    """``line``, as long as it was, with its comments blank, by its ``plain``.

    >>> _without_comments("a '#' # b; c", _unquoted("a '#' # b; c"))
    "a '#'       "
    """
    out, comment = [], False
    for i, (char, mark) in enumerate(zip(line, plain, strict=True)):
        if char == "\n" and mark == "\n":
            comment = False
        elif char == "#" and mark == "\0" and (i == 0 or plain[i - 1] in " \t\n;&|("):
            comment = True
        out.append(" " if comment else char)
    return "".join(out)


def _said_as_text(line: str, plain: str) -> str:
    """``line`` without the ``>`` its quotes hold, by its :func:`_unquoted` ``plain``."""
    return "".join(
        " " if c == ">" and p == "\0" else c for c, p in zip(line, plain, strict=True)
    )


def writes(line: str, *, content: bool = False) -> bool:
    """Whether a shell command line may write files: :data:`WRITE_VERB` in a part of it
    that is not a read (:data:`_READS`), split either way, as in
    :attr:`OwnWork.acting_text`. A verb's name slips into reads: ``git merge-base A B``,
    ``git log --grep merge``, ``git diff add.py``. What a read substitutes is judged too.
    ``content``: may it change what a file *holds*, which ``git add`` and ``git commit``
    do not (a hook that rewrites files as it commits is not seen).

    >>> writes("git add a.py"), writes("git add a.py", content=True)
    (True, False)
    >>> writes("git diff main..fix-commit -- a.py"), writes("git log -1; git stash")
    (False, True)
    >>> writes("cat $(python fix.py)")
    True
    """
    # asked of every line; only the few that pass take a place in the cache
    return bool(WRITE_VERB.search(line)) and _acts(line, content)


@functools.lru_cache(maxsize=2**14)
def _acts(line: str, content: bool) -> bool:
    def acts(part: str) -> bool:
        quiet = _QUIET.sub("", part)
        return not _READS.match(quiet) and not (content and _RECORDS.match(quiet))

    for split in (split_parts, _PARTS.split):
        acting = [
            piece
            for part in split(line)
            for piece in ([part] if acts(part) else _SUBSTITUTES.split(part)[1:])
            if acts(piece)
        ]
        if WRITE_VERB.search(";".join(acting)):
            return True
    return False


@functools.lru_cache(maxsize=2**14)
def may_write(line: str) -> bool:
    """Whether a line runs anything that could write files, known to :data:`WRITE_VERB`
    or not: a part that is no read, no ``git add``/``commit``, no comment and not
    :data:`_HARMLESS`. Weaker than :func:`writes`, so it counts only for a change made
    while the command ran (:meth:`Command.ran_as`).

    >>> may_write("./fmt.sh"), may_write("yq -i '.a = 1' c.yaml")
    (True, True)
    >>> may_write("git status && sleep 30"), may_write("gh pr view 3 | head")
    (False, False)
    >>> may_write("for f in *.py; do ./fix.sh $f; done")
    True
    >>> may_write("i=$((i+1)); s=$(gh pr view 3)"), may_write("env X=1 ./gen.sh")
    (False, True)
    >>> may_write("grep -E 'a|b' log"), may_write("grep -E 'a|b' log | ./gen.sh")
    (False, True)
    """
    line = _NO_OUTPUT.sub("", _QUIET.sub("", line))
    doubt = bool(_IN_DOUBT.search(line))
    if doubt and _any_part_may_write(line):  # as it stands: a `$(` in quotes takes a
        return True  # command after it away below
    for _ in range(_MAX_NESTED):
        if not _SUBSTITUTES.search(line):
            break
        line = _SUM.sub("0", line)
        for m in _SUBSTITUTED.finditer(line):
            held = m[1] or m[2] or ""
            if may_write(held):
                return True
            # `$(tr -d ')'; ./gen)`: it was cut at a bracket in quotes
            doubt = doubt or _unquoted(held) is None
        line = _SUBSTITUTED.sub("0", line)
    if ">" in line and "awk" not in line and (plain := _unquoted(line)) is not None:
        line = _said_as_text(line, plain)  # `rg 'a => b'`; awk writes to a quoted one
    # a quote that runs on, or a substitution left standing (it may hold quotes of its
    # own): nothing says what is quoted, so a part of either way counts
    plain = None if doubt or _SUBSTITUTES.search(line) else _unquoted(line)
    if plain is None:
        return _any_part_may_write(line)
    line = _without_comments(line, plain)
    return any(_judged_split(part) for part in _split_at(line, plain))


#: Commands that write nothing, whatever they are given: no option of theirs names a file
#: to write or a program to run. Short on purpose (:func:`surely_only_looks`).
# fmt: off
_LOOKERS = frozenset((
    "cd", "echo", "printf", "test", "[", "ls", "cat", "head", "tail", "wc", "grep", "cut",
    "tr", "basename", "dirname", "realpath", "readlink", "stat", "du", "true", "false", ":",
    "break", "continue", "sleep",
))
#: What ``git`` and ``gh`` may be asked, by the words after the folder.
_GIT_ASKS = frozenset((
    "status", "log", "diff", "show", "rev-parse", "rev-list", "ls-files", "merge-base",
    "describe",
))
_GH_ASKS = frozenset(
    (what, how)
    for what in ("pr", "issue", "run", "release", "repo")
    for how in ("view", "list", "checks", "status", "diff")
)
#: The options they may be given, each written out: git takes the start of a long one for the
#: whole (``--out=f``).
_GIT_FLAGS = frozenset((
    "--oneline", "--stat", "--short", "--shortstat", "--numstat", "--name-only",
    "--name-status", "--cached", "--staged", "--porcelain", "--branch", "--all", "--graph",
    "--decorate", "--abbrev-ref", "--abbrev-commit", "--show-toplevel", "--git-dir",
    "--git-common-dir", "--show-current", "--is-ancestor", "--count", "--left-right",
    "--no-merges", "--merges", "--quiet", "--verify", "--no-color", "--first-parent",
    "--not", "--remotes", "--branches", "--tags", "--always", "--", "-s", "-sb", "-b", "-q",
    "-p", "-n", "-1", "-z", "-uno", "-a", "-r", "-v", "-vv", "-avv",
))
_GIT_SAYS = re.compile(r"--(?:format|pretty|since|until|author|max-count|abbrev|date)=.*|-n?\d+")
_GH_FLAGS = frozenset((
    "--state", "--json", "--jq", "-q", "-R", "--repo", "--limit", "-L", "--head", "--base",
    "--search", "--author", "--label", "--comments", "--name-only", "--log-failed", "-s",
))
#: Whole answers: nothing but these after ``git branch``, ``remote``, ``stash``, ``worktree``.
_GIT_LISTS = {
    "branch": frozenset(("-a", "-r", "-v", "-vv", "-avv", "--all", "--show-current")),
    "remote": frozenset(("-v",)),
    "stash": frozenset(("list",)),
    "worktree": frozenset(("list", "--porcelain")),
}
# fmt: on
#: The same, where nothing else is given to it: ``sort -rn``, ``sed -n '1,5p' f``.
_PLAIN_LOOK = re.compile(
    r"sort(?: -[bdfghinrRuV]+)*|uniq(?: -[cdiu]+)*"
    r"|sed -n (['\"]?)\d+(?:,(?:\d+|\$))?p\1(?: [\w./][\w./-]*)*"
)

#: What may stand before a command, and what ends a loop or a condition.
_OPENERS = frozenset(("do", "then", "else", "elif", "if", "while", "until", "!", "{"))
_CLOSERS = frozenset(("done", "fi", "}"))
#: A name that no program and no shell reads: ``PATH`` is not one.
_OWN_NAME = r"(?:[a-z_][a-z0-9_]*|[A-Z])"
_KEPT_IN = re.compile(rf"{_OWN_NAME}=[^\n]*")
#: What makes it unsure where a word, a quote or a substitution ends, wherever it stands: a
#: backquote, a backslash, ``$'``, and ``${`` with more than a name in it.
_ODD = re.compile(r"`|\\|\$['\"]|\$\{(?!\w+\})|\$\[|<<|\r")
_COUNTS = re.compile(r"\$\(\([\w\s$+*/%<>=-]*\)\)")
_TO_NOWHERE = re.compile(
    r"(?<![\w$}'\"])[12]?>{1,2}[ \t]*(?:&[12]|/dev/null)(?=[\s;|&)]|$)"
)
#: One that holds neither quotes nor another: ``'$(' ; x ; ')'`` is none.
_INNER = re.compile(r"\$\(([^()'\"]*)\)")
#: One word, with the quotes in it, or what ends a command.
_WORD_OR_END = re.compile(
    r"[ \t]+|(?P<word>(?:'[^']*'|\"[^\"]*\"|[^\s;&|()<>'\"])+)|(?P<end>[;&|\n]+|[()])"
)
#: Stands for what a ``$(...)`` gave.
_GAVE = "\ue001"

#: The longest command :func:`surely_only_looks` reads, and the most that is written out
#: of one that does, in characters.
_LONGEST_LOOK = 20_000
_MOST_LOOKED_AT = 2_000_000


def surely_only_looks(text: str) -> bool:
    """Whether a whole command surely leaves no work anywhere, whatever its variables hold:
    every command in it is one of a short list that cannot write (:data:`_LOOKERS`,
    :data:`_PLAIN_LOOK`, :data:`_GIT_ASKS`), and nothing it says goes to a file. Unlike
    :func:`may_write`, which weighs what is known to write, a doubt here is a no: a
    function, a backquote, a ``case``, an option of git's that is not on the list, a mark
    that may be in quotes or not.

    >>> surely_only_looks("for r in a b; do cd /x/$r && git status -sb | head -3; done")
    True
    >>> surely_only_looks('for r in a b; do n=$(git -C $r log | wc -l); echo "$r; $n"; done')
    True
    >>> [surely_only_looks(f"for b in a b; do {do}; done")
    ...  for do in ("git branch $b", "echo $b | xargs git tag", "make $b", "echo > $b")]
    [False, False, False, False]
    >>> [surely_only_looks(f"for b in a b; do {do}; done")
    ...  for do in ("git remote $(echo $b)", "git -c x=y log", "awk -f a $b", "$do $b")]
    [False, False, False, False]
    """
    commands = _commands(text)
    return commands is not None and all(map(_looks, commands))


def _commands(text: str, *, count: str = "0") -> list[list[str]] | None:
    """The words of each command in ``text``, those in a ``$(...)`` first; ``None`` where a
    doubt is left about where one begins or ends. ``count`` stands for each ``$((...))``."""
    text = re.sub(r"(?<=\s)\\\n", " ", text)
    if len(text) > _LONGEST_LOOK or _GAVE in text:
        return None
    text = _COUNTS.sub(count, text)
    if _ODD.search(text) or "$((" in text:
        return None
    text = _TO_NOWHERE.sub("", text)
    commands: list[list[str]] = []
    while found := _INNER.search(text):
        if (inner := _split_in_words(found.group(1))) is None:
            return None
        commands += inner
        text = text[: found.start()] + _GAVE + text[found.end() :]
    outer = None if "$(" in text else _split_in_words(text)
    return None if outer is None else commands + outer


def _split_in_words(text: str) -> list[list[str]] | None:
    """:func:`_commands` of a text whose substitutions were taken out. What no word and no
    end of a command begins with is a doubt: a redirect, a quote that never closes."""
    commands: list[list[str]] = [[]]
    at = 0
    while at < len(text):
        found = _WORD_OR_END.match(text, at)
        if not found or (found["word"] or "").startswith("#"):
            return None
        at = found.end()
        if found["word"]:
            commands[-1].append(found["word"])
        elif found["end"] == "(":
            if any(w not in _OPENERS for w in commands[-1]):
                return None  # `f ()` makes a function, `a=(...)` a list
        elif found["end"]:
            commands.append([])
    return commands


#: The :data:`_LOOKERS` whose words name no folder and no file.
_NAMES_NO_PLACE = frozenset(
    ("echo", "printf", "tr", "true", "false", ":", "break", "continue", "sleep", "gh")
)


#: What ``test`` asks about a file: ``-d``, not ``-n`` (a text) or ``-eq`` (a number).
_OF_A_FILE = re.compile(r"-(?:[a-mo-yA-Z]|nt|ot|ef)$")

#: A variable where it is used, and the ones whose value the check knows without being told.
_NAMED = re.compile(r"\$\{?(\w+)\}?")
_KNOWN_OUTSIDE = frozenset(("HOME", "PP"))


def _names_in_places(text: str) -> set[str] | None:
    """The variables in the folders and files that a command which only looks looks in;
    ``None`` where one of those is not told by the command itself: it comes from another
    command's answer, from ``read``, from outside, or from a name that is given later.

    >>> _names_in_places("for r in a b; do n=$(git -C /x/$r log | wc -l); echo $n; done")
    {'r'}
    >>> [_names_in_places(f"for r in a b; do {do}; done")
    ...  for do in ("git -C $(cat $r) log", "o=$(cat $r); ls /x/$o", "ls $o", "ls $o; o=$r")]
    [None, None, None, None]
    """
    commands = _commands(text, count=_GAVE)
    if commands is None:
        return None
    given: dict[str, list[str]] = {}
    places: list[str] = []
    for words in commands:
        while words and words[0] in _OPENERS:
            words = words[1:]
        first, *rest = words or [":"]
        if not rest and _KEPT_IN.fullmatch(first):
            name, value = first.split("=", 1)
            given.setdefault(name, []).append(value)
        elif first == "for":  # with no list it takes what the script was given
            given.setdefault(rest[0], []).extend(rest[2:] or [_GAVE])
        elif first == "read":
            for name in rest:
                given.setdefault(name, []).append(_GAVE)
        elif first == "git":
            places += [folder for at, folder in itertools.pairwise(rest) if at == "-C"]
        elif first in ("test", "["):  # `-d x` asks about a folder, `a = b` compares text
            places += [x for how, x in itertools.pairwise(rest) if _OF_A_FILE.match(how)]
        elif first not in _NAMES_NO_PLACE:
            places += rest

    told = set(_KNOWN_OUTSIDE)

    def is_told(word: str) -> bool:
        left = _NAMED.sub("", word)
        return not ("$" in left or _GAVE in left) and _used_names(word) <= told

    while more := {n for n in given.keys() - told if all(map(is_told, given[n]))}:
        told |= more
    if not all(map(is_told, places)):
        return None
    for name in told - _KNOWN_OUTSIDE:  # each is given before it is used
        begins = re.search(rf"(?<![\w$]){name}=|\bfor[ \t]+{name}\b", text)
        used = re.search(rf"\$\{{?{name}\b", text)
        if used and not (begins and begins.start() < used.start()):
            return None
    return {name for place in places for name in _used_names(place)} - _KNOWN_OUTSIDE


def _used_names(text: str) -> set[str]:
    return {found.group(1) for found in _NAMED.finditer(text)}


def _looks(words: list[str]) -> bool:
    """:func:`surely_only_looks` of one command, as its words.

    >>> _looks(["do", "git", "-C", "$r", "status"]), _looks(["git", "branch", "x"])
    (True, False)
    """
    while words and words[0] in _OPENERS:
        words = words[1:]
    if not words:
        return True
    first, *rest = words
    if first in _CLOSERS or (not rest and _KEPT_IN.fullmatch(first)):
        return not rest
    if first == "for" or first == "read":
        names = rest[:1] if first == "for" else [w for w in rest if w != "-r"]
        return bool(names) and all(re.fullmatch(_OWN_NAME, name) for name in names)
    if first in _LOOKERS:
        # `-v` names a variable to set, or runs what stands in an index
        return first not in ("printf", "test", "[") or not any(
            w[0] == "$" or re.sub(r"['\"]", "", w).startswith("-v") for w in rest
        )
    if first in ("git", "gh"):
        return _asks(first, rest)
    return bool(_PLAIN_LOOK.fullmatch(" ".join(words)))


def _bare_dollar(word: str) -> bool:
    """Does ``word`` hold a variable outside quotes: one that may split into several words?"""
    return "$" in re.sub(r"'[^']*'|\"[^\"]*\"", "", word)


def _asks(tool: str, words: list[str]) -> bool:
    """Is ``git`` or ``gh``, given ``words``, surely only asked?

    >>> _asks("git", ["-C", '"$r"', "log", "--oneline", "-3", "main..feat"])
    True
    >>> [_asks("git", said.split()) for said in ("log $o", "diff --out=f", "branch --list x")]
    [False, False, False]
    """
    while tool == "git" and words[:1] in (["-C"], ["--no-pager"]):
        words = words[1 if words[0] == "--no-pager" else 2 :]
    if not words or any(_GAVE in w or "{" in w.replace("${", "") for w in words):
        return False
    verb, *rest = words
    if verb in _GIT_LISTS and tool == "git":
        need = {"list"} if verb in ("stash", "worktree") else set()
        return need <= set(rest) <= _GIT_LISTS[verb]
    if tool == "gh":
        if not rest or (verb, rest[0]) not in _GH_ASKS:
            return False
        return all(
            w in _GH_FLAGS or re.match(r"[\w'\"$]", w) for w in rest[1:]
        ) and not any(w.strip("'\"").startswith("-") for w in rest[1:] if w[0] in "'\"")
    # a word that is a variable, or in quotes, may be an option, or more than one word
    return verb in _GIT_ASKS and all(
        w in _GIT_FLAGS
        or _GIT_SAYS.fullmatch(w)
        or (re.match(r"[\w./@^:]", w) and not _bare_dollar(w))
        for w in rest
    )


def _judged_split(part: str) -> bool:
    """:func:`_part_may_write` of a part split where nothing is quoted; and of each piece of
    it, where its quotes hold a separator and it may run what they hold."""
    part = _after_openers(part)
    if _part_may_write(part):
        return True
    return not _TEXT_ARGUMENTS.match(part) and _any_part_may_write(part)


def _any_part_may_write(text: str) -> bool:
    """:func:`_part_may_write` of each part of ``text``, split either way."""
    return any(_part_may_write(part) for split in _SPLITS for part in split(text))


def _after_openers(part: str) -> str:
    """``part`` from the command it runs on (:data:`_BEFORE`)."""
    at = 0
    while (before := _BEFORE.match(part, at)) and before.end() > at:
        at = before.end()
    return part[at:]


def _part_may_write(part: str) -> bool:
    # an assignment's value may hold a command too, and is dropped with the openers
    if any(may_write(held) for held in _SUBSTITUTES.split(part)[1:]):
        return True
    part = _after_openers(part)
    if not part.strip(" \t;)}&") or part.lstrip().startswith("#"):
        return False
    # `find . "-delete"`, `sort \\-o f`: an option is one however it is written
    for said in {part, part.translate(_NO_MARKS)}:
        known = _READS.match(said) or _RECORDS.match(said) or _HARMLESS.match(said)
        if not known or _READ_INTO_A_FILE.match(said):
            return True
    return False


#: A part that writes text it holds to a file (``echo ... >> notes``, ``printf ... >
#: out``): the branch names in it are what it says, not branches it acted on (#663).
_SAYS = re.compile(r"\s*(?:echo|printf)(?![\w-])")

#: An ``echo``/``printf`` simple command whose words go nowhere but the screen or a file:
#: not piped on (``printf feat | xargs git branch`` acts on what it prints), the whole
#: command between separators. Removed from :attr:`OwnWork.branch_text`.
_SAYS_ALONE = re.compile(
    r"(?:^|(?<=[;&\n]))[ \t]*(?:echo|printf)(?![\w-])(?:[^|;&\n]|&(?=>)|(?<=>)&(?!>))*"
    r"(?:(?<!>)(?=[;\n]|&(?![>&]?>))|(?<!>)(?=&&)|$)",
    re.MULTILINE,
)

#: A command that leaves a job running after it returns: a lone ``&`` anywhere,
#: or ``nohup``, ``setsid``, ``disown``, ``tmux new -d``, ``screen -d``. Its window for
#: unnamed changes is not capped at :data:`LAST_WINDOW`, like a background call's.
_DETACHED = re.compile(
    r"(?<![&|>])&(?![&>])|(?<![\w-])(?:nohup|setsid|disown)(?![\w-])"
    r"|" + _up_to(r"\btmux[ \t]+new\b") + r"[ \t]-d"
    r"|" + _up_to(r"\bscreen\b") + r"[ \t]-d",
    re.MULTILINE,
)

#: A read that also writes with an option (``sort -o``, ``find -fls``, ``tree -o``):
#: never one that writes only its redirect (#663's second review).
_READ_THAT_WRITES = re.compile(
    r"\s*(?:sort|uniq|tree|find)(?![\w-])|.*\s(?:-o|--output(?:=\S*)?|-fls|-fprint\w*)(?:\s|$)"
)

#: A read told to write a file: ``sort -o f``, ``uniq in out``, ``git diff --output=f``.
_READ_INTO_A_FILE = re.compile(
    r"\s*(?:(?:sort|tree)(?![\w-])[^\n]*\s['\"]?(?:-[^\s-]*o|--o)"
    r"|uniq\s+(?:-\S+\s+)*(?:-|[^\s-]\S*)\s+\S"
    r"|find(?![\w-])[^\n]*\s['\"]?-(?:fls|fprint)"
    r"|git(?![\w-])[^\n]*\s['\"]?--out)"
)

#: Files a heredoc may write as text, not a script that runs later (#663's review: ``cat
#: > /tmp/do.sh <<EOF`` then ``bash /tmp/do.sh``).
_TEXT_FILE = re.compile(
    r"\.(?:md|markdown|txt|text|json|jsonl|log|ya?ml|toml|csv|tsv|html?|rst|org)$",
    re.IGNORECASE,
)

#: A heredoc opener (``<<EOF``, ``<<-'EOF'``, ``<< "EOF"``), and its delimiter word.
_HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*\\?(['\"]?)([^\s'\"<>;|&()\\]+)\1")

#: A command whose heredoc is text written to a file (``cat > f <<EOF``, ``tee f
#: <<EOF``), not a script run by a shell or an interpreter.
_TEXT_HEREDOC = re.compile(r"\s*(?:cat|tee)(?![\w-])")

#: A line that opens by moving to another folder: ``cd <dir> &&``, ``cd <dir>;``.
_CD = re.compile(r"\s*cd\s+([^\s;&|()]+)\s*&&")

#: A simple command that only changes folder: ``cd <dir>``.
_CD_PART = re.compile(r"\s*cd\s+([^\s;&|()]+)\s*$")

#: The folder a line moves to or points git at: ``cd <dir>``, ``pushd <dir>``, ``-C <dir>``.
_MOVES_TO = re.compile(r"(?:(?<![\w-])(?:cd|pushd)|\s-C)\s+([^\s;&|()]+)")

#: The quoted text a command is given as a message, a title or a body.
_A_MESSAGE = re.compile(
    r"((?<![\w-])(?:-[a-zA-Z]*m|--(?:message|body|title))(?:\s+|=))"
    r"(\"(?:[^\"\\]|\\.)*\"|'[^']*')",
    re.DOTALL,
)
#: ... but for one that runs something, or holds a move: a quote that ends there too.
_MAY_RUN = re.compile(r"\$\(|`|(?<![\w-])cd\s")
#: ... and a line that opens one as a heredoc.
_A_MESSAGE_HEREDOC = re.compile(
    r"(?<![\w-])(?:(?:-[a-zA-Z]*m|--(?:message|body|title))(?:\s+|=)\"\$\(cat"
    r"|(?:-F|--file|--body-file)(?:\s+|=)-)\s*$"
)


def _without_messages(text: str) -> str:
    """``text`` without the messages it gives, but for one that runs something.

    >>> _without_messages('cd "$W/a" && git commit -qm "a fix" && bash -c "cd a"')
    'cd "$W/a" && git commit -qm "" && bash -c "cd a"'
    """
    return _A_MESSAGE.sub(lambda m: m[0] if _MAY_RUN.search(m[2]) else m[1] + '""', text)


#: A variable of a word; a name that is no such use of one; and what hands what a command
#: prints on to another.
_VALUE_OF = re.compile(r"\$\{?(\w+|[@*_-])")
_NAMES_IT = re.compile(r"(?<![\w$])(?<!\$\{)[A-Za-z_]\w*")
_HANDS_ON = re.compile(
    r"(?<![\w.-])xargs(?![\w-])"
    # a word of prose too: only where a command may stand
    r"|(?:^|[;|&({!'\"]|(?<![\w-])(?:while|until|if|elif|do|then|else|time)\s|=\S{0,40}\s)[ \t]*"
    r"(?:read|parallel|mapfile|readarray)(?![\w-])",
    re.MULTILINE,
)

#: What runs a program, and what in one may run git or go to a folder.
_A_PROGRAM = re.compile(
    r"(?<![\w-])(?:python|perl|node|ruby|uv\s+run|bun|deno)(?![a-z-])"
)
_RUNS_COMMANDS = re.compile(
    r"subprocess|child_process|\bos\.|[Pp]open|\bsystem\b|\bexec\w*\s*\(|spawn|chdir"
    r"|\bqx\b|Repo\("
)
#: A group, a loop or a function, whose output all goes on to one more place.
_ALL_GOES_ON = re.compile(
    r"(?:[)}]|(?<![\w-])(?:done|fi|esac))[ \t]*(?:<+[ \t]*[^\s|<>]+[ \t]*)?(?:\|(?!\|)|&?\d?>)"
    r"|(?<![\w-])(?:exec|function)\s|\w[ \t]*\([ \t]*\)\s*[{(]"
)

#: What only passes on, changed, what it is piped: no folder is acted on by it.
_PASSES_ON = re.compile(
    r"\s*(?:cut|tr|nl|column|sed\s+-n\s+['\"]?[\d,$]+p)(?![\w-])(?![^>]*>)"
)
#: A command's output taken as words, which may be a folder's path.
_TAKES_WORDS = re.compile(r"\$\(|`|[<>]\(")
#: A part that gives a name a value, which no read does: ``tree=/w/fix``.
_GIVES_A_NAME = re.compile(r"\s*\w+=")


def _only_looks(part: str) -> bool:
    """Is ``part`` surely no more than a read of what it names?

    >>> [_only_looks(p) for p in ("git -C /w log", "head=$(git -C /w commit)", "make")]
    [True, False, False]
    """
    return bool(_READS.match(_QUIET.sub("", part))) and not (
        _GIVES_A_NAME.match(part)
        or _TAKES_WORDS.search(part)
        or _READ_INTO_A_FILE.match(part)
    )


def _acting_parts(line: str) -> list[str]:
    """The parts of ``line`` but for those that only look, with nothing after them in the
    line that may act on what they print, and for a bare ``cd``, whose folder is where the parts
    after it run: the whole line where that cannot be told.

    >>> _acting_parts("rg x /w/a | head; ls -d /w/b | sh; make")
    [' ls -d /w/b ', ' sh', ' make']
    >>> _acting_parts('git log | grep "a')
    ['git log | grep "a']
    """
    plain = _unquoted(line)
    if plain is None or _TAKES_WORDS.search(line) or plain.rstrip().endswith("|"):
        return [line]
    out = []
    at = 0
    piped: list[str] = []
    for found in [*_PARTS.finditer(plain), None]:
        piped.append(line[at : found.start() if found else len(line)])
        if not found or found[0] != "|":
            moves = len(piped) == 1 and _CD_PART.fullmatch(piped[0])
            if not moves and not all(
                _only_looks(p) or _PASSES_ON.match(_QUIET.sub("", p)) for p in piped
            ):
                out += piped
            piped = []
        at = found.end() if found else at
    return [p for p in out if p.strip()]


#: ``git -C <dir> ...``: a part git runs in another folder.
_GIT_IN = re.compile(r"\s*git\s+-C\s+([^\s;&|()]+)")

#: What a shell says of a ``cd`` that did not move it, whatever the shell and its language.
_CD_FAILED = re.compile(r"\bcd:")

#: Any change of folder on a line.
_ANY_CD = re.compile(r"(?<![\w-])(?:cd|pushd|popd)(?![\w-])")


def _said_or_kept(found: re.Match) -> str:
    """What :data:`_SAYS_ALONE` leaves of an ``echo``/``printf``: nothing when it is
    text (its quotes balanced, nothing run inside it, every target a text file or none),
    else the command as it was (#663's second review: ``printf '...' > do.sh; bash
    do.sh`` and ``echo $(git checkout -b x)`` act)."""
    said = found.group(0)
    if any(mark in said for mark in ("$(", "`", ">(", "<(", "&>")):
        return said
    if said.count("'") % 2 or said.count('"') % 2:
        return said
    if not all(_TEXT_FILE.search(w.strip("'\"")) for w in _REDIRECT.findall(said)):
        return said
    return " "


def _quoted_at(line: str, at: int) -> bool:
    """Is position ``at`` of ``line`` inside quotes, as the shell reads them (a
    backslash escapes outside single quotes only)? Enough to tell a quoted ``<<`` from
    a heredoc."""
    return next(itertools.islice(_quoted_from_start(line), at, None))


def _quoted_from_start(line: str) -> Iterator[bool]:
    """:func:`_quoted_at` of each position of ``line`` and of its end, in turn."""
    quote, escaped, prev = "", False, " "
    for i, char in enumerate(line):
        yield bool(quote) or escaped  # `\<<EOF` is no heredoc either
        if escaped:
            escaped, prev = False, "\\"  # an escaped character opens and ends nothing
            continue
        elif char == "\\" and quote != "'":  # no escape inside '...', one in $'...'
            escaped = True
        elif quote:
            quote = "" if char == quote[-1] else quote
        elif char == "'" and prev == "$":
            quote = "$'"
        elif char in "'\"":
            quote = char
        elif char == "#" and prev in " \t;&|(":
            # a comment: nothing after it opens a heredoc
            yield from itertools.repeat(True, len(line) - i)
            return
        prev = char
    yield bool(quote) or escaped


def _data_heredoc(line: str, opener: re.Match) -> bool:
    """Is the heredoc this line opens text written to a file, not a script (#663)? Only
    a ``cat``/``tee`` heredoc that is not piped on, whose every target is a text file
    (:data:`_TEXT_FILE`) or which has none (``cat <<EOF`` prints)."""
    if _quoted_at(line, opener.start()):
        return False
    head = line[: opener.start()].rsplit("|", 1)[-1]
    head = head.rsplit("&&", 1)[-1].rsplit(";", 1)[-1]
    tail = line[opener.end() :]
    if not _TEXT_HEREDOC.match(head) or "|" in tail:
        return False
    words = _REDIRECT.findall(head + " " + tail)
    if re.match(r"\s*tee(?![\w-])", head):
        words += [w for w in head.split()[1:] if not w.startswith("-")]
    return all(_TEXT_FILE.search(w.strip("'\"")) for w in words)


#: The option before a file whose text is a message.
_FROM_A_FILE = r"(?:-F|--(?:file|body-file|notes-file))(?:\s+|=)['\"]?[^\s'\"]*"


def _writes_a_note(line: str, opener: re.Match, text: str) -> bool:
    """Is that heredoc text written to a text file (:func:`_data_heredoc`) which the
    command ``text`` names nowhere else, but to give it as a message? One that it reads
    again may be a list of folders, or run.

    >>> line = "cat > n.md <<E"
    >>> note = lambda more: _writes_a_note(line, _HEREDOC.search(line), line + more)
    >>> note("; gh pr create -F n.md"), note("; bash n.md")
    (True, False)
    """
    if not _data_heredoc(line, opener):
        return False
    head = re.split(r"&&|[|;]", line[: opener.start()])[-1]
    names = [
        re.escape(os.path.basename(to.strip("'\"")))
        for to in _REDIRECT.findall(f"{head} {line[opener.end() :]}")
    ]
    return bool(names) and all(
        len(re.findall(name, text)) - len(re.findall(_FROM_A_FILE + name, text)) == 1
        for name in names
    )


def _leaves(here: str, root: str) -> bool:
    """Is ``here`` outside the working tree at ``root``: not under it, or inside a working
    tree of its own nested in it (``.claude/worktrees/x``)?"""
    if not _under(here, root):
        return True
    step = Path(here)
    while str(step) != root and _under(str(step), root):
        if (step / ".git").exists():
            return True
        step = step.parent
    return False


def _joined(word: str, cwd: str) -> str:
    """``word`` as an absolute, normalised path against ``cwd``, symlinks not followed."""
    word = word.replace(HIDDEN_SPACE, " ")
    if word[:1] in ("~", "$"):  # asked of every word of every command
        home = str(Path.home())
        word = re.sub(r"^(?:~|\$HOME|\$\{HOME\})(?=/|$)", lambda _: home, word)
    return os.path.normpath(os.path.join(cwd, word)) if cwd or os.path.isabs(word) else ""


#: A redirect that writes nothing: ``2>&1``, ``>/dev/null``.
_QUIET = re.compile(r"\d?>{1,2}\s*(?:&\d|/dev/null)")

#: A redirect to a file, as :data:`WRITE_VERB` reads one, with its target.
_REDIRECT = re.compile(r"(?<![<>&\d])>{1,2}\s*([^\s&<>;|()]+)")

#: Any redirect to a file, ``&> out`` and ``2> err`` too.
_TO_A_FILE = re.compile(r"(?<![<>])(?:&|(?<!\d)\d{1,3})?>{1,2}\|?\s*([^\s&<>;|()]+)")

#: What sends a download nowhere.
_NO_OUTPUT = re.compile(r"\s(?:-[sSLfkIv]*o|--output)[ =]?/dev/null(?![\w./-])")

#: A hold stated in a pull request (thorwhalen/my_skills#224): a body line ``Held: <why>``,
#: or a title opening ``HELD``, ``Held:`` or ``[Held]``.
_HELD_LINE = re.compile(
    r"^\s*[*_]{0,2}held\s*:[*_]{0,2}\s*(?!(?:no|none|n/a)\b)\w",
    re.IGNORECASE | re.MULTILINE,
)
_HELD_TITLE = re.compile(r"^\s*(?:HELD\b(?!-)|[Hh]eld\s*:|\[[Hh]eld\])")

#: The default branches when a repository's remote names none.
DEFAULT_BRANCHES = ("main", "master")

_IN_PROGRESS = (
    "MERGE_HEAD",
    "rebase-merge",
    "rebase-apply",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
)

#: Seconds of slack around a command's window when a change it names no path for is
#: attributed to it (clocks, a write that lands as the next call starts).
WRITE_SLACK = 60.0

#: Slack around the time a command really ran, when nothing says it writes.
CLOCK_SLACK = 2.0

#: How long the session's last command may go on writing, when no later call bounds it.
LAST_WINDOW = 3600.0

#: A word of a shell command that may be a path.
_TOKEN = re.compile(r"""[^\s'"`;|&()<>=]+""")


#: Checkouts a package or version manager keeps for itself (Homebrew, pyenv, nvm, ...),
#: relative to the home folder unless absolute. Their uncommitted state is the tool's,
#: never a session's work, and ``git status`` over Homebrew's tree outlasted the
#: reaper's two minutes at a load of 114. Only that status is skipped there: a commit
#: a session made in one (a tap of its own) is still checked.
TOOL_HOMES = (
    "/opt/homebrew",
    "/usr/local/Homebrew",
    "/home/linuxbrew/.linuxbrew",
    ".pyenv",
    ".nvm",
    ".rbenv",
    ".oh-my-zsh",
    ".rustup",
)


def data_roots() -> tuple[str, ...]:
    """Where apps keep their data: ``$XDG_DATA_HOME``, else ``~/.local/share``. Uncommitted
    state in a checkout under one is an app's store (equerry's verdicts, say), not a
    session's work. An ``$XDG_DATA_HOME`` that holds the home folder is ignored."""
    home = os.path.realpath(Path.home())
    root = os.path.realpath(
        os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    )
    if _under(home, root):
        root = os.path.realpath(Path.home() / ".local" / "share")
    return (root,)


def tool_roots() -> tuple[str, ...]:
    """:data:`TOOL_HOMES` resolved: folders whose checkouts' uncommitted state is a
    package manager's, never the home folder itself."""
    home = os.path.realpath(Path.home())
    tools = (os.path.realpath(Path.home() / t) for t in TOOL_HOMES)
    return tuple(dict.fromkeys(t for t in tools if t != home))


# --------------------------------------------------------------------------------------
# What the session did


def _under(path: str, root: str) -> bool:
    root = root.rstrip(os.sep) or os.sep
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _above(paths: Iterable[str]) -> frozenset[str]:
    """Every folder one of ``paths`` is under (:func:`_under`), and the paths themselves:
    ``root in _above(paths)`` is ``any(_under(p, root) for p in paths)`` for a ``root``
    with no separator at its end, asked once for all roots (#808).

    >>> sorted(_above(["/a/b/c", "/a/b"])) if os.sep == "/" else ["/", "/a", "/a/b", "/a/b/c"]
    ['/', '/a', '/a/b', '/a/b/c']
    """
    out: set[str] = set()
    for path in paths:
        out.add(path)
        end = path.rfind(os.sep)
        while end >= 0:
            folder = path[:end] or os.sep
            if folder in out:
                break  # and so is all that is above it
            out.add(folder)
            end = path.rfind(os.sep, 0, end)
    return frozenset(out)


@dataclass(frozen=True)
class _Paths:
    """Many paths, asked many times which folder holds one of them: each question is a
    look-up, whatever their number (#808)."""

    paths: frozenset[str]

    @functools.cached_property
    def above(self) -> frozenset[str]:
        return _above(self.paths)

    @functools.cached_property
    def by_fold(self) -> dict[str, list[str]]:
        """:attr:`above`, by folded spelling."""
        found: dict[str, list[str]] = {}
        for one in sorted(self.above):
            found.setdefault(_folded(one), []).append(one)
        return found

    def any_under(self, root: str) -> bool:
        """Is one of them ``root``, or in it?"""
        return (root.rstrip(os.sep) or os.sep) in self.above

    def holds(self, path: str) -> bool:
        """Is one of them the file ``path``, or in the folder ``path``, under any spelling
        the disk takes for it (#743)?"""
        return self.any_under(path) or self.other_spelling(path)

    def other_spelling(self, path: str) -> bool:
        """... under another spelling of it than ``path`` (:func:`_spells`)."""
        path = path.rstrip(os.sep) or os.sep
        return _spells(path, self.by_fold.get(_folded(path), ()))


@dataclass(frozen=True)
class _Writes:
    """A session's shell lines, sorted by whether a line is known to write
    (:func:`writes`): what :meth:`OwnWork.wrote` asks of every changed file, read off the
    commands once."""

    #: The files its writing lines name, or redirect to.
    named: _Paths
    #: Per command with lines that write in the folder they ran in or in one they name:
    #: ``(folder, folder before symlinks, paths named)`` of each.
    known: tuple[tuple[Command, tuple[tuple[str, str, frozenset[str]], ...]], ...]
    #: Per command, its other lines, as :attr:`Command.line_heres` has them.
    others: tuple[tuple[Command, tuple[tuple[str, str, str, str], ...]], ...]


def _word(token: str) -> re.Pattern:
    return re.compile(r"(?<![\w.-])" + re.escape(token) + r"(?![\w.-])")


def _expanded(token: str) -> str:
    """``token`` with a leading ``~``, ``$HOME`` or ``$PP`` put in full."""
    if token[:1] not in "~$":
        return token
    home, pp = str(Path.home()), os.environ.get("PP")
    token = re.sub(r"^(?:~|\$HOME|\$\{HOME\})(?=/|$)", lambda _: home, token)
    if pp:
        token = re.sub(r"^(?:\$PP|\$\{PP\})(?=/|$)", lambda _: pp, token)
    return token


@functools.lru_cache(maxsize=2**16)
def _real_folder(path: str) -> str:
    return os.path.realpath(path)


def _real(path: str) -> str:
    """``os.path.realpath(path)``, its folder looked up once: a session's commands hold
    hundreds of thousands of words, nearly all in a few folders (#808)."""
    folder, name = os.path.split(path)
    if os.name == "nt" or name in ("", os.curdir, os.pardir):
        return os.path.realpath(path)
    path = os.path.join(_real_folder(folder), name)
    try:
        linked = stat.S_ISLNK(os.lstat(path).st_mode)
    except OSError:
        return path  # not there, as realpath has it; a NUL still raises ValueError
    return os.path.realpath(path) if linked else path


def _resolve(token: str, cwd: str) -> str | None:
    """A command word as a real absolute path, or ``None`` when it cannot be one."""
    token = token.strip().rstrip(",").replace(HIDDEN_SPACE, " ")
    if not token or token.startswith("-") or "://" in token or "$(" in token:
        return None
    token = _expanded(token)
    if "$" in token:
        return None
    if not os.path.isabs(token):
        if not cwd:
            return None
        token = os.path.join(cwd, token)
    try:
        if _apart(token):
            return os.path.normpath(token)
        return _real(token)
    except ValueError:  # a NUL or half a character: no path, and never a raise (#642)
        return None


#: How many folders one line of a command may have run in before those that are not there
#: are left out, and before the session is kept instead (:meth:`Command._there`).
FEW_FOLDERS, MAX_FOLDERS = 8, 64


def _apart(path: str) -> bool:
    """Another app's data (:func:`crowsnest.guard.is_app_data`): not even looked at, since
    macOS asks the person first."""
    if "library" not in path.lower():
        return False
    from crowsnest.guard import is_app_data

    return is_app_data(path)


@functools.lru_cache(maxsize=2**14)
def _is_dir(path: str) -> bool:
    return not _apart(path) and os.path.isdir(path)


@functools.lru_cache(maxsize=2**12)
def _worktree_since(folder: str) -> float:
    """When the linked worktree that holds ``folder`` was put there: git writes its
    ``.git`` file then. 0 for a main checkout, whose ``.git`` is a folder, and for none."""
    here = folder
    while not _apart(here):
        try:
            found = os.lstat(os.path.join(here, ".git"))
        except OSError:
            here, below = os.path.dirname(here), here
            if here == below:
                break
            continue
        return found.st_mtime if stat.S_ISREG(found.st_mode) else 0.0
    return 0.0


#: The two ways a line is cut into parts; one that acts under either counts.
_SPLITS: tuple[Callable[[str], list[str]], ...] = (split_parts, _PARTS.split)


#: What stands before a heredoc although the line is inside double quotes there: ``"$(cat
#: <<EOF``.
_RUNS_IN_QUOTES = re.compile(r"\$\(\s*[\w-]+[^()'\"]*")


def _held_lines(lines: Sequence[str]) -> list[tuple[int, str] | None]:
    """For each line that starts inside a heredoc or a quote an earlier line opened: that
    line's number, and what follows the quote's end (``""``: nothing). ``None`` for a line
    of its own.

    >>> _held_lines(["cat <<E", "make", "E", 'gh x --body "a', 'make" && ls', "ls"])
    [None, (0, ''), (0, ''), None, (3, ' && ls'), None]
    """
    return [held and held[:2] for held in _held_text(lines)]


def _held_text(lines: Sequence[str]) -> list[tuple[int, str, str] | None]:
    """:func:`_held_lines`, each with the part of the line the shell reads for
    substitutions: a double-quoted text's, or a heredoc's whose end word is not quoted.

    >>> _held_text(["cat <<E", "$(make)", "E", "cat <<'E'", "$(make)", "E"])[1::3]
    [(0, '', '$(make)'), (3, '', '')]
    """
    out: list[tuple[int, str, str] | None] = []
    ends: list[tuple[str, bool, bool]] = []
    opened, quote = 0, ""
    for k, line in enumerate(lines):
        if ends:
            end, tabs, read = ends[0]
            if (line.lstrip("\t") if tabs else line) == end:
                ends.pop(0)
                read = False
            out.append((opened, "", line if read else ""))
            continue
        own, held = line, bool(quote)
        if held:
            shut = _quote_end(line, quote)
            own = "" if shut is None else line[shut:]
            out.append((opened, own, line[:shut] if quote == '"' else ""))
            quote = quote if shut is None else ""
        else:
            out.append(None)
        if own:
            ends = list(_heredoc_ends(own))
            quote = _open_quote(own)
            if (ends or quote) and not (held and _HELD_ON.match(own)):
                opened = k
    return out


def _runs_in_text(texts: Sequence[str]) -> list[str]:
    """Of each line of one text (:func:`_held_text`), what runs in it: what ``$(...)`` and
    backquotes hold, which may go on over several lines. One behind a backslash is text,
    and so is a sum.

    >>> _runs_in_text(["a $(./gen.sh) b `x`", "\\\\`c\\\\` $((1+2))", "$(cd d", "make) e"])
    ['./gen.sh;x', '', 'cd d', 'make']
    """
    out, depth, quote, ticks = [], 0, "", False
    for text in texts:
        ran: list[str] = []
        i = 0
        while i < len(text):
            char = text[i]
            inside = depth or ticks
            if char == "\\" and quote != "'":
                if inside:
                    ran.append(text[i : i + 2])
                i += 2
                continue
            if char == "`" and not depth:
                ticks = not ticks
                ran.append(";" if ran else "")
            elif not inside and text.startswith("$((", i):
                i += 3
                continue
            elif not inside and text.startswith("$(", i):
                depth, quote = 1, ""
                ran.append(";" if ran else "")
                i += 2
                continue
            elif depth:
                if quote:
                    quote = "" if char == quote else quote
                elif char in "'\"":
                    quote = char
                elif char in "()":
                    depth += 1 if char == "(" else -1
                if depth:
                    ran.append(char)
            elif ticks:
                ran.append(char)
            i += 1
        out.append("".join(ran).strip(";"))
    return out


#: What follows a quote's end when the command that opened it goes on: more words of it.
_HELD_ON = re.compile(r"[^\n;&|]*$")


def _quote_end(line: str, quote: str) -> int | None:
    """Where ``quote``, open at the start of ``line``, has ended."""
    escaped = False
    for i, char in enumerate(line):
        if escaped:
            escaped = False
        elif char == "\\" and quote != "'":
            escaped = True
        elif char == quote[-1]:
            return i + 1
    return None


def _open_quote(line: str) -> str:
    """The quote still open at the end of ``line`` (``""``: none)."""
    quote, escaped, prev = "", False, " "
    for char in line:
        if escaped:
            escaped, char = False, "\\"
        elif char == "\\" and quote != "'":
            escaped = True
        elif quote:
            quote = "" if char == quote[-1] else quote
        elif char in "'\"":
            quote = "$'" if char == "'" and prev == "$" else char
        elif char == "#" and prev in " \t;&|(":
            return ""
        prev = char
    return quote


def _heredoc_ends(line: str) -> Iterable[tuple[str, bool, bool]]:
    """Each heredoc ``line`` opens: the word that ends it, whether tabs may precede it, and
    whether the shell runs what its text substitutes (the word is not quoted)."""
    openers = list(_HEREDOC.finditer(line))
    quoted = list(_quoted_from_start(line)) if openers else []
    for opener in openers:
        at = opener.start()
        paren = max(line.rfind(c, 0, at) for c in "()")
        if paren > 0 and line[paren - 1 : paren + 1] == "((":
            continue  # `$((1<<20))` shifts a number
        if quoted[at] and not _RUNS_IN_QUOTES.fullmatch(line, max(paren - 1, 0), at):
            continue
        plain = not opener.group(1) and "\\" not in opener[0]
        yield opener.group(2), opener[0].startswith("<<-"), plain


def _leaves_a_command_open(line: str) -> bool:
    """Does ``line`` end inside a substitution, so that the next lines run
    (``x="$(cd docs``)?"""
    for _ in range(_MAX_NESTED):
        line = _SUM.sub("0", line)
        held = [m[1] or m[2] or "" for m in _SUBSTITUTED.finditer(line)]
        if any(_unquoted(text) is None for text in held):
            return True  # cut at a bracket in quotes: it may go on
        if not held:
            break
        line = _SUBSTITUTED.sub("0", line)
    return bool(_SUBSTITUTES.search(line))


def _only_says(line: str) -> bool:
    """Is what ``line`` opens (a heredoc, a quote) text to its command, which runs
    nothing: ``cat > f <<EOF``, ``gh pr create --body "...``?

    >>> _only_says("cat > do.sh <<EOF"), _only_says("bash <<EOF")
    (True, False)
    >>> _only_says('gh pr create --body "Two'), _only_says('echo "$(ls')
    (True, False)
    """
    opener = _HEREDOC.search(line)
    if opener and "|" not in line[opener.end() :]:
        head = re.split(r"&&|[|;]", line[: opener.start()])[-1]
        if _TEXT_HEREDOC.match(head):
            return True
    if _IN_DOUBT.search(line) or (
        not any(_heredoc_ends(line)) and _leaves_a_command_open(line)
    ):
        return False
    return not may_write(line)


def without_heredocs(text: str) -> str:
    """A command without the bodies of its heredocs: what is written there is a file's
    text or another program's script, not lines this shell runs.

    >>> without_heredocs("cat > n.md <<'E'\\ngit commit -m x\\nE\\nls")
    "cat > n.md <<'E'\\nls"
    """
    kept: list[str] = []
    ends: list[tuple] = []  # the bodies still to come, as the line opened them
    for line in text.splitlines():
        if ends:
            end, tabs, _ = ends[0]
            if (line.lstrip("\t") if tabs else line) == end:
                ends.pop(0)
            continue
        kept.append(line)
        ends += _heredoc_ends(line)
    return "\n".join(kept)


@dataclass(frozen=True)
class Command:
    """One shell command of the session: where it ran, when (epoch seconds, 0 unknown)."""

    text: str
    cwd: str = ""
    at: float = 0.0
    until: float = float("inf")
    #: Run with ``run_in_background``: its window is not capped at :data:`LAST_WINDOW`.
    background: bool = False
    #: When its own result came back (0: unknown). See :meth:`ran_as`.
    ended: float = 0.0
    #: Its result says that a ``cd`` in it failed, so that what came after ran where the
    #: shell was before.
    cd_failed: bool = False
    #: Its variables are put in, in other spellings of it judged beside it
    #: (:func:`_spelled`): what it cannot read, they may.
    spelled: bool = False
    #: It is one of those other spellings, not what the session wrote.
    respelled: bool = False
    #: Words already resolved, ``(word, cwd) -> real path or None``: one dict that
    #: :func:`own_work` shares across a session's commands, so a word is resolved once a
    #: read, however many checkouts and paths ask about it.
    resolved: dict = field(default_factory=dict, compare=False, repr=False)
    #: Each line's paths (``None``: the whole command), computed on first ask: the
    #: unlanded check asks once per checkout and once per changed path.
    _named: dict = field(default_factory=dict, init=False, compare=False, repr=False)
    #: :meth:`part_cwds` per way of splitting.
    _parts: dict = field(default_factory=dict, init=False, compare=False, repr=False)

    def ran_when(self, changed: Sequence[float]) -> bool:
        """Could a change at one of the times ``changed`` (none: the path is gone) be this
        command's? Its window runs from when it was called to the session's next command,
        with :data:`WRITE_SLACK` either side; unknown times count."""
        if not changed or not self.at:
            return True
        first, last = self.at - WRITE_SLACK, self.until + WRITE_SLACK
        return any(first <= c <= last for c in changed)

    def ran_as(self, changed: Sequence[float]) -> bool:
        """:meth:`ran_when` for a command nothing says writes (:func:`may_write`): only
        while it ran, to its own result where that is known, with :data:`CLOCK_SLACK`
        either side. An edit the session's tools made between two calls is not in it."""
        if not changed or not self.at:
            return True
        last = self.ended if self.ended and not self.background else self.until
        return any(self.at - CLOCK_SLACK <= c <= last + CLOCK_SLACK for c in changed)

    @property
    def lines(self) -> list[str]:
        return self.text.replace("\\\n", " ").splitlines()

    @functools.cached_property
    def line_cwds(self) -> list[tuple[str, str, str]]:
        """Each line as ``(text, folder, joined)``: the folder it runs in, which is the
        command's own unless the line opens with ``cd <dir> &&`` (#583: a session working
        in a worktree runs ``cd ~/worktrees/x && ...`` from the shared checkout it started
        in); then ``text`` is the rest of the line, ``folder`` the real path of ``<dir>``
        and ``joined`` the same before symlinks are followed (what decides whether the
        line left a checkout). Only ``&&`` moves it: after ``cd x;`` or on the next line
        the rest runs even when the ``cd`` failed. A line with a second ``cd``, a
        ``pushd``, or a ``cd`` it cannot resolve (``cd -``, ``cd $X``) stays where the
        command ran."""
        out = []
        for line in self.lines:
            found = _CD.match(line)
            word = found.group(1).strip("'\"") if found else ""
            target = (
                found
                and len(_ANY_CD.findall(line)) == 1
                and self._resolve(word, self.cwd)
            )
            if target:
                out.append((line[found.end() :], target, _joined(word, self.cwd)))
            else:
                out.append((line, self.cwd, self.cwd))
        return out

    def part_cwds(self, split: Callable[[str], list[str]] | None = None):
        """Each part of each line (``split``, default :func:`split_parts`) with the
        folder it runs in: the line's (:attr:`line_cwds`), moved by a bare ``cd <dir>``
        part, which holds for the rest of the command's lines, as the shell keeps it
        (#663's reviews). After a ``cd`` it cannot resolve, a part comes once for each
        folder it may run in: where it was, and where the command ran. Kept per split:
        the check asks again for every worktree (#642)."""
        split = split or split_parts
        if split not in self._parts:
            self._parts[split] = tuple(self._part_cwds(split))
        return self._parts[split]

    @functools.cached_property
    def _after_quote(self) -> list[str]:
        """For a line that starts in a quote it was not taken as the text of
        (:attr:`_held`), what comes after that quote; else ``""``."""
        found = zip(_held_lines(self.lines), self._held)
        return [held[1] if held and not text else "" for held, text in found]

    @functools.cached_property
    def _held(self) -> list[tuple[int, str] | None]:
        """:func:`_held_lines`, only for what holds text: a script's lines run."""
        lines = self.lines
        said: dict[int, bool] = {}
        out = []
        for held in _held_lines(lines):
            if held and held[0] not in said:
                said[held[0]] = _only_says(lines[held[0]])
            out.append(held if held and said[held[0]] else None)
        return out

    @functools.cached_property
    def _run_in_text(self) -> list[str]:
        """What runs of each line that is held as text (:attr:`_held`): what an unquoted
        heredoc or a double-quoted text substitutes there; else ``""``."""
        texts: dict[int, dict[int, str]] = {}  # the line that opened it -> its lines
        for k, (text, held) in enumerate(zip(_held_text(self.lines), self._held)):
            if held:
                texts.setdefault(text[0], {})[k] = text[2]
        out = [""] * len(self._held)
        for of in texts.values():
            for k, runs in zip(of, _runs_in_text(list(of.values()))):
                out[k] = runs
        return out

    @functools.cached_property
    def line_heres(self) -> list[tuple[str, str, str, str]]:
        """:attr:`line_cwds`, and each line once more for every other folder a part of it
        may run in after a ``cd`` of its own or on an earlier line (:meth:`part_cwds`):
        what a write is looked for in, where one folder too many only keeps. Last, the
        part of the line that runs (:func:`may_write`): not a body's or a message's text."""
        moved: dict[int, dict[str, None]] = {}
        for split in _SPLITS:
            for k, _, here in self._walk(split):
                moved.setdefault(k, {})[here] = None
        out = []
        for k, (line, here, joined) in enumerate(self.line_cwds):
            runs = held[1] if (held := self._held[k]) else line
            out.append((line, here, joined, runs))
            others = [h for h in moved.get(k, ()) if h != here]
            out += [(line, h, h, runs) for h in others]
            # as if it began in the quote, too; and what its text substitutes
            for also in filter(None, (self._after_quote[k], self._run_in_text[k])):
                out.append((line, here, joined, also))
                out += [(line, h, h, also) for h in others]
        return out

    def _part_cwds(self, split: Callable[[str], list[str]]):
        return ((part, here) for _, part, here in self._walk(split))

    def _walk(self, split: Callable[[str], list[str]]):
        """``(line number, part, folder it runs in)`` for :meth:`part_cwds`."""
        moved_to: tuple[str, ...] = ()
        lost = False  # once a `cd` cannot be read, every later folder may be the start
        text, outside = (
            False,
            (),
        )  # in a heredoc's text, and where the shell was before it
        for k, (line, here_, _) in enumerate(self.line_cwds):
            if text != bool(self._held[k]):
                if text:  # a `cd` in the text moved nothing, or a script's reader there
                    moved_to = self._there(*(outside or (self.cwd,)), *moved_to)
                text, outside = not text, moved_to
            opened = here_ != self.cwd  # by `cd <dir> &&`
            heres = moved_to if moved_to and not opened else (here_,)
            if opened and moved_to:  # and a relative <dir> is read where it was
                word = _CD.match(self.lines[k]).group(1).strip("'\"")
                also = (self._resolve(word, h) for h in moved_to)
                heres = self._there(here_, *filter(None, also))
            for part in split(line):
                moved = _CD_PART.match(part)
                if moved:
                    word = moved.group(1).strip("'\"")
                    found = {self._resolve(word, h) for h in heres}
                    lost = lost or None in found
                    # a `cd` it cannot resolve (`cd -`, `cd "$X"`): the parts after it
                    # count both where it was and where the command ran (doubt keeps)
                    heres = (
                        self._there(*heres, self.cwd)
                        if None in found
                        else self._there(*found, *((self.cwd,) if lost else ()))
                    )
                    moved_to = heres
                    continue
                for here in heres:
                    yield k, part, here
            if opened and not text and heres != (self.cwd,):
                # the lines after it stay there, or where they were had the `cd` failed
                moved_to = self._there(*heres, *(moved_to or (self.cwd,)))

    @staticmethod
    def _there(*folders: str) -> tuple[str, ...]:
        """``folders`` once each; past a few, only those that are there, since every ``cd``
        that may have failed doubles them. Raises past :data:`MAX_FOLDERS`: a folder left
        out would be work nobody looked at, and a check that raises keeps the session."""
        out = tuple(dict.fromkeys(folders))
        if len(out) > FEW_FOLDERS:
            out = tuple(f for f in out if _is_dir(f)) or out[:FEW_FOLDERS]
        if len(out) > MAX_FOLDERS:
            raise RuntimeError(f"one command may have run in over {MAX_FOLDERS} folders")
        return out

    def paths(self, line: str | None = None, cwd: str | None = None) -> frozenset[str]:
        """The real paths a line (or the whole command) names, relative words read
        against ``cwd`` (default: where the command ran)."""
        cwd = self.cwd if cwd is None else cwd
        if (line, cwd) not in self._named:
            words = _TOKEN.findall(self.text if line is None else line)
            self._named[(line, cwd)] = frozenset(
                p for w in words if (p := self._resolve(w, cwd))
            )
        return self._named[(line, cwd)]

    def redirect_targets(self, line: str, cwd: str) -> frozenset[str] | None:
        """The files a line writes when its only write is a redirect (``> out``,
        ``>> notes``), as real paths; ``None`` when it writes some other way too, or a
        target cannot be read (``> $D/x``: then the folder it ran in is in scope)."""
        if any(mark in line for mark in ("$(", "`", "<(", ">(")):
            return None  # `echo "$(./fmt.sh)" > log` runs the formatter
        quiet = _QUIET.sub("", line)
        plain = _unquoted(quiet)
        if plain is None:
            return None  # a quote runs on: which `>` is a redirect cannot be told
        # Looked for outside quotes, so `echo "a >" && make && echo " b"` holds none and a
        # name with a space is whole; what stands after a quoted one counts beside them.
        found = list(_TO_A_FILE.finditer(plain))
        real = [m.span(1) for m in found]
        loose = [w.strip("'\"") for w in _REDIRECT.findall(quiet)]
        if not real and not loose:
            return None
        rest = _said_as_text(quiet, plain)
        for m in found:
            rest = rest[: m.start()] + " " * (m.end() - m.start()) + rest[m.end() :]
        if ">" in rest or writes(rest):
            return None
        # only a known read or text writes nothing but its redirect: `pre-commit run -a
        # > log` still reformats files (#663's review)
        if not all(
            (_READS.match(part) or _SAYS.match(part) or _TEXT_HEREDOC.match(part))
            and not _READ_THAT_WRITES.match(part)
            for split in (split_parts(rest), _PARTS.split(rest))
            for part in split
            if part.strip()
        ):
            return None
        try:
            words = [w for a, b in real for w in shlex.split(quiet[a:b])]
        except ValueError:
            return None
        found = [self._resolve(w, cwd) for w in (*words, *loose)]
        return None if None in found else frozenset(found)

    def _resolve(self, word: str, cwd: str | None = None) -> str | None:
        key = (word, self.cwd if cwd is None else cwd)
        if key not in self.resolved:
            self.resolved[key] = _resolve(*key)
        return self.resolved[key]

    @functools.cached_property
    def moves_unseen(self) -> bool:
        """Does it move to a folder, or point git at one, that cannot be read here?"""
        return any(
            self._resolve(word.strip("'\""), here) is None
            for line, here, _ in self.line_cwds
            for word in _MOVES_TO.findall(line)
        )

    @functools.cached_property
    def _moves_unread(self) -> bool:
        """:attr:`moves_unseen`, but not for a text it only writes, nor for a ``cd -``
        back from a folder it moved to itself."""
        moved = False
        for (line, here, _), held in zip(self.line_cwds, self._held):
            for word in () if held else _MOVES_TO.findall(line):
                back = moved and word == "-"
                if not back and self._resolve(word.strip("'\""), here) is None:
                    return True
                moved = True
            moved = moved or here != self.cwd
        return False

    def unread(self, root: str) -> bool:
        """May it have written in ``root`` although nothing it says shows it: it moved to
        a folder that cannot be read, in no spelling of it either? One that ran on in the
        background must name the folder: its window holds other sessions' changes."""
        return (
            self._moves_unread
            and not self.spelled
            and (not self.background or os.path.basename(root) in self.text)
        )

    @functools.cached_property
    def moves_to_gone(self) -> bool:
        """Did it run in, or move to, a folder that is not there any more, or is another
        worktree now, made at the same path since?"""

        def gone(folder: str) -> bool:
            return not _is_dir(folder) or _worktree_since(folder) > self.until

        return any(gone(here) for _, here, _ in self.line_cwds) or any(
            (to := self._resolve(word.strip("'\""), here)) and gone(to)
            for line, here, _ in self.line_cwds
            for word in _MOVES_TO.findall(line)
        )

    @functools.cached_property
    def _moved_first(self) -> str:
        """The folder that an opening ``cd <dir> &&`` moved every commit-making line to,
        the ones after it too; ``""`` when one stands before it, or a later line moves
        again."""
        for k, (_, here, _) in enumerate(self.line_cwds):
            if here != self.cwd:
                later = any(_ANY_CD.search(line) for line in self.lines[k + 1 :])
                return "" if later else here
            if _COMMITS.search(self.lines[k]):
                break
        return ""

    @functools.cached_property
    def _commits_from(self) -> frozenset[str]:
        """The folders its commit-making parts ran in or pointed git at (``git -C <dir>
        commit``). A line that opens with ``cd <dir> &&`` moves the lines after it too."""
        ran = set()
        for part, here in self.part_cwds():
            if _COMMITS.search(part):
                at = self._moved_first or here if here == self.cwd else here
                to = _GIT_IN.match(part)
                ran.add((to and self._resolve(to.group(1).strip("'\""), at)) or at)
        return frozenset(ran)

    @functools.cached_property
    def _runs_a_program(self) -> bool:
        """Does it run a program whose text, in it, may run git in a folder of its own?"""
        return bool(_A_PROGRAM.search(self.text) and _RUNS_COMMANDS.search(self.text))

    @functools.cached_property
    def _named_to_act(self) -> frozenset[str]:
        """The paths it names, and the folders it moved to and acted in, but for what it
        surely only searched or looked at (:func:`_acting_parts`): a commit it made is not
        there. Every path where what it reads may tell it where to go (``ls -d w/* |
        xargs``, ``cd "$d"``)."""
        if (
            _HANDS_ON.search(self._own_words)
            or (self.moves_unseen and not self.spelled)
            or _ALL_GOES_ON.search(_QUIET.sub("", "\n".join(self.lines)))
            or self._runs_a_program
        ):
            return self.paths()
        out: set[str] = set()
        for line, held in zip(self.lines, _held_lines(self.lines)):
            for part in [line] if held else _acting_parts(line):
                out |= self.paths(part)
        for split in _SPLITS:  # a part acting under either counts
            for part, here in self.part_cwds(split):
                acts = part.strip() and not _only_looks(part)
                if acts and not _ONLY_SAYS.fullmatch(_QUIET.sub("", part)):
                    out |= {here} - {self.cwd}
        return frozenset(out)

    @functools.cached_property
    def _works_out_a_folder(self) -> bool:
        """Does it move to a folder that cannot be read here and that it works out itself:
        from what it reads or a command prints, in a program written in it, or by a
        variable it sets (``for d in``)?
        A spelling with that variable put in answers for one that is ``spelled``."""
        if _HANDS_ON.search(self._own_words) or self._runs_a_program:
            return True
        if self.spelled:
            return False
        named = set(_NAMES_IT.findall(self.text))
        return any(
            _TAKES_WORDS.search(line)
            or any(not v[0].isalpha() or v in named for v in _VALUE_OF.findall(to))
            for line, here, _ in self.line_cwds
            for to in _MOVES_TO.findall(line)
            if self._resolve(to.strip("'\""), here) is None
        )

    @functools.cached_property
    def _own_words(self) -> str:
        """Its text without the messages it gives and the notes it writes (a heredoc into
        a text file that it names no more, or only as a message), so that a folder's name
        in it may be the folder."""
        out, dropped = [], -1
        for k, (line, held) in enumerate(zip(self.lines, _held_lines(self.lines))):
            if held and held[0] == dropped:
                out.append(held[1])
                continue
            out.append(line)
            opener = _HEREDOC.search(line)
            if opener and (
                _writes_a_note(line, opener, self.text)
                or _A_MESSAGE_HEREDOC.search(line[: opener.start()])
            ):
                dropped = k
        return _without_messages("\n".join(out))

    def moves_unseen_to(self, root: str) -> bool:
        """Does it move to a folder that cannot be read here, which may be ``root``: does
        it hold that folder's name? As a word, ``fix`` is not named by
        ``test_fix_it.py``, nor by a message about a fix; but where it works the folder
        out itself, any part of its text may be where the name comes from."""
        name = os.path.basename(root)
        if name not in self.text or not self.moves_unseen:
            return False
        whole = rf"(?:(?<![\w.-])|(?<=\\[nt])){re.escape(name)}(?![\w-]|\.\w)"
        return self._works_out_a_folder or bool(re.search(whole, self._own_words))

    @functools.cached_property
    def commits_near(self) -> frozenset[str]:
        """Where a commit it made may be: the folders its commit-making parts ran in
        (:attr:`_commits_from`), and every path it names to act on, of those still there.
        Where a ``cd`` in it failed, wherever else it may have been, too."""
        ran = self._commits_from
        if self.cd_failed:
            ran |= {self.cwd, *(here for _, here in self.part_cwds())}
        named = {p for p in self._named_to_act if os.path.exists(p)}
        return frozenset({h for h in ran or {self.cwd} if _is_dir(h)} | named)

    @functools.cached_property
    def commits_gone(self) -> frozenset[str]:
        """The names of the folders it made commits in that are not there any more, and of
        those above them that are not either: a worktree that was moved since keeps in
        git the name it was made with."""
        names = set()
        for here in self._commits_from:
            while here and not _is_dir(here) and here != os.path.dirname(here):
                names.add(os.path.basename(here))
                here = os.path.dirname(here)
        return frozenset(map(_as_git_names, names))

    def reaches(self, root: str) -> bool:
        """Did it run in ``root``, make a commit there, or name a path in it that it did
        not only read?"""
        return any(
            _under(p, root) for p in (self.cwd, *self._commits_from, *self._named_to_act)
        )


def _branch_parts(text: str) -> list[str]:
    """The parts of a command that may act on a branch they name: no read, and no text it
    writes into a file or only says (see :attr:`OwnWork.branch_text`)."""
    lines, end, body, plain = [], "", [], False
    for line in text.replace("\\\n", " ").splitlines():
        if end:
            if line.strip() == end:
                # an unquoted delimiter runs `$(...)` and backticks in its body
                if plain and any("$(" in b or "`" in b for b in body):
                    lines += body
                end, body = "", []
            else:
                body.append(line)
            continue
        opener = _HEREDOC.search(line)
        if opener and _data_heredoc(line, opener):
            end = opener.group(2)
            plain = not opener.group(1) and "\\" not in opener.group(0)
        lines.append(line)
    lines += body  # a heredoc never closed is not text: keep what followed
    said = _SAYS_ALONE.sub(_said_or_kept, "\n".join(lines))
    return [
        part
        for split in (split_parts(said), _PARTS.split(said))
        for part in split
        if not _READS.match(_QUIET.sub("", part))
    ]


@dataclass(frozen=True)
class OwnWork:
    """A session's own acts: files its edits wrote, its shell commands, where it ran, and
    the branch names it named without a command (``EnterWorktree``)."""

    written: frozenset[str] = frozenset()
    commands: tuple[Command, ...] = ()
    cwds: frozenset[str] = frozenset()
    names: tuple[str, ...] = ()
    #: Where the session started: the first ``cwd`` of its main transcript (#663).
    home: str = ""
    #: Per path its edit tools wrote: every line those calls added and removed, or
    #: ``None`` when one of them does not say (#641). See :meth:`owns_dirt`.
    lines: tuple[tuple[str, tuple[frozenset, frozenset] | None], ...] = ()

    @functools.cached_property
    def _lines_of(self) -> dict:
        return dict(self.lines)

    def other_spellings(self, path: str) -> bool:
        """Did its edit tools write this very file, or a file in this very folder, under
        a path that differs only in letter case (#698) or in how an accent is composed
        (#743)? macOS keeps the spelling of a name and ignores it, so
        ``Foo.py`` and ``foo.py`` are two paths in a transcript and one file on the disk,
        and git may report as ``Src/`` a folder the session wrote as ``src/``."""
        return self._written.other_spelling(path)

    @functools.cached_property
    def _written(self) -> _Paths:
        return _Paths(self.written)

    def by_tools_only(self, path: str, *, root: str) -> bool:
        """Its edit tools wrote ``path`` and no writing shell command could have
        (:meth:`wrote` without :attr:`written`)."""
        return path in self.written and not self.wrote(path, root=root, tools=False)

    def owns_dirt(
        self,
        path: str,
        plus: Iterable[str],
        minus: Iterable[str],
        *,
        landed: str | Callable[[], BareText],
    ) -> bool:
        """Is any of ``path``'s uncommitted change (``plus``/``minus``: the lines ``git
        diff HEAD`` adds and removes) this session's? It is not only on proof that the
        session's own change landed (#641: a shared file keeps other sessions' lines
        after this one's landed): every piece its edit tools added is in ``landed`` (the
        file at HEAD, or what gives it made bare, asked for only when needed), none is
        among ``plus``, and none it removed is among ``minus``. Anything else keeps, and
        so do lines it wrote that are not known, or wrote under another spelling of the
        path (:meth:`other_spellings`).

        Pieces are compared without whitespace and with curly quotes made straight: a
        formatter's ``mine = 1`` is the session's ``mine=1``, and the Edit tool writes
        a file's own quote style. A piece counts when a line holds it: an edit's first
        and last lines are often part of a line ("timeout=30" in "run(cmd, timeout=30)").
        """
        mine = self._lines_of.get(path)
        if mine is None or self.other_spellings(path):
            return True
        added, removed = ({_bare(p) for p in side} - {""} for side in mine)
        if not added:
            return True

        def among(pieces: set, lines: Iterable[str]) -> bool:
            # evidence it is still the session's is read leniently: within a line, or
            # across lines a formatter wrapped (the + lines joined)
            shown = [_bare(line) for line in lines]
            joined = "".join(shown)
            return any(p in line for p in pieces for line in shown) or any(
                p in joined for p in pieces
            )

        if among(added, plus) or among(removed, minus):
            return True
        # evidence it landed is read strictly: each piece at word boundaries in HEAD
        # ("retries=3" is not in "max_retries=3"), wrapped lines allowed
        head = landed() if callable(landed) else BareText(landed)
        return not all(_landed_in(head.text, p, joined=head.joined) for p in added)

    @functools.cached_property
    def text(self) -> str:
        """Every command the session ran in the checkout, and the names it used, as one text."""
        return "\n".join((*(c.text for c in self.commands), *self.names))

    @functools.cached_property
    def acting_text(self) -> str:
        """:attr:`text` without the read-only parts of its commands (:data:`_READS`): a
        ``git show B:file`` or ``git log main..B`` reads a branch, it does not make it
        theirs (#583).

        Made once per instance (#638): :meth:`names_branch` asks it once per branch of
        every checkout, and rebuilding it each time was 70% of a full roster's CPU (1,843
        rebuilds of 17 sessions' commands, 1.25M quote-aware splits)."""
        # a part acting under either split counts: quote-aware splitting keeps a quoted
        # `&` from hiding `--head X`, the plain one keeps an unbalanced quote (an
        # apostrophe in a comment, `$'it\\'s'`) from swallowing a push (#583 reviews)
        parts = (
            part
            for cmd in self.commands
            for split in (split_parts(cmd.text), _PARTS.split(cmd.text))
            for part in split
            if not _READS.match(_QUIET.sub("", part))
        )
        return "\n".join((*parts, *self.names))

    @functools.cached_property
    def branch_text(self) -> str:
        """:attr:`acting_text` without the text the session wrote into files (#663): the
        body of a ``cat > report <<EOF`` heredoc and an ``echo ... >> notes`` line name
        branches it wrote *about*. A heredoc fed to a shell or an interpreter (``bash
        <<EOF``, ``python - <<EOF``, ``ssh host <<EOF``) is a script and still counts."""
        kept = [part for cmd in self.commands for part in _branch_parts(cmd.text)]
        return "\n".join((*kept, *self.names))

    def names_branch(self, branch: str) -> bool:
        """Whether a command that may act on it (not a read, :data:`_READS`, nor text it
        wrote into a file, :attr:`branch_text`), or a name, mentions ``branch`` as a
        whole word."""
        text = self.branch_text
        # The substring test first: a hundred times faster than the word pattern, whose
        # look-behind keeps the regex engine from scanning for the literal (#638).
        return bool(branch) and branch in text and bool(_word(branch).search(text))

    def wrote(
        self, path: str, *, root: str, tools: bool = True, came: bool = False
    ) -> bool:
        """Did the session write ``path`` (absolute, real), in a checkout at ``root``?

        Yes when its edits wrote it (or a file inside it, for an untracked folder), when a
        writing command names it, or when a writing command ran in or named a folder
        holding it and the path changed while that command ran (a script, a formatter, a
        ``git stash pop``). A path that no longer exists counts under such a folder. So
        does one that changed while a command ran in a folder nothing can tell
        (:meth:`Command.unread`): doubt keeps.
        ``tools=False`` asks only of the shell, and whether it may have changed what the
        path *holds*: staging and committing a file its edit tools wrote does not.
        ``came``: git has the path as untracked or added. A file moved, copied or unpacked
        here keeps its old mtime, and its later ctime says when it came; on a file that
        was there, a later ctime may be a ``chmod``.
        """
        if tools and self._written.holds(path):
            return True
        writing = self._writing if tools else self._writing_content
        if writing.named.holds(path):
            return True
        try:
            seen = os.lstat(path)
            changed = (seen.st_mtime,)
            if came and seen.st_ctime > seen.st_mtime:
                changed += (seen.st_ctime,)
        except OSError:
            changed = ()

        def in_scope(cmd: Command, here: str, joined: str, named: Iterable[str]) -> bool:
            scope = {p for p in named if _under(p, root)}
            if _under(here, root):
                scope.add(here)
            if _under(cmd.cwd, root) and not _leaves(joined, root):
                # A `cd` inside the checkout (an npm workspace, a package folder)
                # may still write at its root: the start folder stays in scope.
                scope.add(cmd.cwd)
            return any(_under(path, d) for d in scope)

        for cmd, lines in writing.known:
            if cmd.ran_when(changed) and any(in_scope(cmd, *line) for line in lines):
                return True
            if changed and cmd.at and cmd.ran_as(changed) and cmd.unread(root):
                return True
        for cmd, lines in writing.others:
            if not cmd.ran_as(changed):
                continue
            for line, here, joined, runs in lines:
                if not may_write(runs):
                    continue
                targets = cmd.redirect_targets(line, here)
                if targets is not None:
                    # its one write is a redirect: the files it reads are not written
                    # (`grep x a.py > out`, #663)
                    if _holds_one_of(path, targets):
                        return True
                    continue
                named = cmd.paths(line, here)
                if _holds_one_of(path, named):
                    return True  # one it only may have written: while it ran, as above
                if cmd.ran_when(changed) and in_scope(cmd, here, joined, named):
                    return True
        return False

    @functools.cached_property
    def _writing(self) -> _Writes:
        return self._sorted_lines(content=False)

    @functools.cached_property
    def _writing_content(self) -> _Writes:
        return self._sorted_lines(content=True)

    def _sorted_lines(self, *, content: bool) -> _Writes:
        """Its commands' lines as :class:`_Writes` (``content`` as in :func:`writes`). Asked
        of every changed file of every worktree, reading the lines again each time was
        most of the check's time (#808)."""
        names: set[str] = set()
        known, others = [], []
        for cmd in self.commands:
            writing, rest = [], []
            for line, here, joined, runs in cmd.line_heres:
                if not writes(line, content=content):
                    rest.append((line, here, joined, runs))
                    continue
                targets = cmd.redirect_targets(line, here)
                if targets is not None:
                    # its one write is a redirect: the files it reads are not written
                    # (`grep x a.py > out`, #663)
                    names |= targets
                    continue
                named = cmd.paths(line, here)
                names |= named
                writing.append((here, joined, named))
            if writing:
                known.append((cmd, tuple(writing)))
            if rest:
                others.append((cmd, tuple(rest)))
        return _Writes(_Paths(frozenset(names)), tuple(known), tuple(others))

    def worked_in(self, worktree: str) -> bool:
        """Did the session work in this worktree, not only look at it (#663)? It started
        there (:attr:`home`), its edits wrote there, it made commits there, or one of its
        commands that is not a read (:data:`_READS`) ran there or names a path there. An
        ``ls``, ``git status`` or ``git log`` in another session's worktree is a look."""
        wt = os.path.realpath(worktree)
        if self.home and _under(self.home, wt):
            return True
        return (
            self._written.any_under(wt)
            or self.committed_in(wt)
            or self._acted_on.any_under(wt)
        )

    @functools.cached_property
    def _acted_on(self) -> _Paths:
        """The folders its commands that are not reads ran in, and the paths they name:
        made once, since :meth:`worked_in` is asked of every worktree (#642: splitting
        each command again for each of them was most of the check's time)."""
        out: set[str] = set()
        for cmd in self.commands:
            # a part acting under either split counts, as in acting_text
            for split in _SPLITS:
                for part, here in cmd.part_cwds(split):
                    if cmd.respelled:  # a survey's loop now names what it only looks at
                        part = _looped(part)
                    if part.strip() and not _READS.match(_QUIET.sub("", part)):
                        out.add(here)
                        out |= cmd.paths(part, here)
        return _Paths(frozenset(out))

    def reached_dirs(self, is_dir: Callable[[str], bool]) -> set[str]:
        """The folders its commands ran in, a ``cd`` followed, and the folder of every
        path they name against the folder they ran in. ``is_dir`` is asked first of the
        folder a word would start in: nearly every word is no path, and resolving each
        one costs more than all the rest of the check."""
        out: set[str] = set()
        seen: set[tuple[str, str]] = set()
        for cmd in self.commands:
            for split in _SPLITS:
                for part, here in cmd.part_cwds(split):
                    out.add(here)
                    for word in _TOKEN.findall(part):
                        if (word, here) in seen or word.startswith("-") or "://" in word:
                            continue
                        seen.add((word, here))
                        word = _expanded(word)
                        start = word.split("/", 1)[0]
                        if start and not is_dir(_joined(start, here)):
                            continue  # an absolute path starts nowhere: it is walked
                        path = _joined(word, here)
                        while not is_dir(path) and path != os.path.dirname(path):
                            path = os.path.dirname(path)
                        out.add(path)
        return {p for p in out if p and is_dir(p)}

    @functools.cached_property
    def _reached(self) -> _Paths:
        """Where its commands ran and every path they name (:meth:`Command.reaches`), and
        the folders it ran in."""
        named = (
            {c.cwd, *c.paths(), *(c._commits_from if _COMMITS.search(c.text) else ())}
            for c in self.commands
        )
        return _Paths(self.cwds.union(*named))

    @functools.cached_property
    def _committed(self) -> _Paths:
        """Where its commit-making commands ran and every path they name to act on, a
        ``cd`` in two steps followed."""
        named = ({c.cwd, *c._commits_from, *c._named_to_act} for c in self._making)
        return _Paths(frozenset().union(*named))

    @functools.cached_property
    def commits_in_gone(self) -> bool:
        """Did it make a commit in a folder that is not there any more?"""
        return any(c.commits_gone for c in self._making)

    def ran_in(self, worktree: str) -> bool:
        """Did the session run in, edit in, or name this worktree?"""
        wt = os.path.realpath(worktree)
        return self._written.any_under(wt) or self._reached.any_under(wt)

    def committed_in(self, worktree: str) -> bool:
        """Did a commit-making command run in this worktree, or name it to act on?"""
        wt = os.path.realpath(worktree)
        return self._committed.any_under(wt)

    def named_to_commit_in(self, worktree: str) -> bool:
        """Did a commit-making command name a path in this worktree to act on, or move
        there from another folder?"""
        wt = os.path.realpath(worktree)
        return any(
            _under(p, wt) and p != c.cwd and os.path.lexists(p)  # not `git`, not `x`
            for c in self._making
            for p in (*c._commits_from, *c._named_to_act)
        )

    def committing_in(
        self, root: str, *, beside: Iterable[str] = (), made_as: str = ""
    ) -> list[Command]:
        """Its commit-making commands that may have committed in this worktree: one that
        ran in it or named a path there (not in a worktree of ``beside`` that lies inside
        it); or that moved to a folder that cannot be read (``cd "$W/fix"``) and holds its
        folder's name, since on a busy machine another session commits in the same
        seconds; or that made one in a folder that is gone and had the name this worktree
        was made with (``made_as``, git's own name for it): it was moved since."""
        inner = [w for w in beside if w != root and _under(w, root)]
        if made_as and _as_git_names(os.path.basename(root)) == _as_git_names(made_as):
            # it has the name it was made with: `w12` was no `w1` whose name was taken
            made_in = frozenset({_as_git_names(made_as)})
        else:
            made_in = _folders_named(made_as)
        return [
            c
            for c in self._making
            if any(
                _under(p, root) and not any(_under(p, w) for w in inner)
                for p in c.commits_near
            )
            or c.moves_unseen_to(root)
            or not made_in.isdisjoint(c.commits_gone)
        ]

    def committing_away(self) -> list[Command]:
        """Its commit-making commands that may have run in a worktree that is gone."""
        return [c for c in self._making if c.moves_unseen or c.moves_to_gone]

    @functools.cached_property
    def _making(self) -> tuple[Command, ...]:
        return tuple(c for c in self.commands if _COMMITS.search(c.text))

    def commit_on(self, repo: Path, branch: str, *, roots: Iterable[str], run) -> str:
        """The newest commit of the local ``branch`` that no remote holds and that was made
        while a commit-making command of its own, one that ran in or named a path in one
        of ``roots``, was running; ``""`` for none. A shared checkout's ``main`` keeps
        other sessions' commits too. One that moved to a folder that cannot be read counts
        where it holds that folder's name, as in :meth:`committing_in`."""
        making = [
            c
            for c in self._making
            if any(c.reaches(r) or c.moves_unseen_to(r) for r in roots)
        ]
        if not making:
            return ""
        log = run.ask(
            ["log", "--format=%ct %H", f"refs/heads/{branch}", "--not", "--remotes"],
            cwd=repo,
        )
        for line in log.splitlines():
            made, _, commit = line.partition(" ")
            if any(c.ran_as((float(made),)) for c in making):
                return commit
        return ""

    @functools.cached_property
    def branches_made(self) -> frozenset[str]:
        """The names its commands gave a new branch (``git switch -c X``, ``git push origin
        HEAD:X``), which may be gone here since: merged, and deleted."""
        return frozenset(
            name
            for found in _BRANCH_MADE.findall(self.acting_text)
            for name in found
            if name
        )

    def stashed(self) -> bool:
        """Whether the session pushed a stash."""
        return any(_STASH_PUSH.search(cmd.text) for cmd in self.commands)

    def named_by_a_write(self, path: str, *, root: str) -> bool:
        """Did a writing command name ``path`` itself, or a folder above it that is
        inside the checkout at ``root`` (not ``root`` itself)?"""
        named = self._named_by_writes.paths
        return path in named or any(
            folder in named and folder != root and _under(folder, root)
            for folder in _above([path])
        )

    @functools.cached_property
    def _named_by_writes(self) -> _Paths:
        """Every path a writing command's line names, one it only redirects from too."""
        return _Paths(
            frozenset().union(
                *(
                    cmd.paths(line, here)
                    for cmd in self.commands
                    for line, here, *_ in cmd.line_heres
                    if writes(line)
                )
            )
        )

    def writes_inside(self, folders: Iterable[str]) -> bool:
        """Did its edits, or a writing command, name a path at or below one of
        ``folders``?"""
        return any(
            self._written.any_under(f) or self._named_by_writes.any_under(f)
            for f in folders
        )

    def stashed_in(self, roots: Iterable[str]) -> bool:
        """Whether the session pushed a stash in one of these worktrees: a ``git stash``
        that ran in one, ``cd``'d into one, or names a path in one."""
        roots = [os.path.realpath(r) for r in roots]
        # a stash pushed after a `cd`/`-C` it cannot resolve (`cd "$REPO" && git stash`)
        # may be in any of them: doubt counts it
        # a command without the word pushes none, and most have none (#642)
        stashing = [c for c in self.commands if "stash" in c.text.lower()]
        for cmd in stashing if roots else ():
            lost = False  # once a move cannot be read, every later line may be anywhere
            for line, here, _ in cmd.line_cwds:
                lost = lost or any(
                    cmd._resolve(word.strip("'\""), here) is None
                    for word in _MOVES_TO.findall(line)
                )
                if lost and _STASH_PUSH.search(line):
                    return True
        # a line that names one of them (`W=<root>; cd $W && git stash`), or a part run
        # in one, a bare `cd` on an earlier line included
        by_line = any(
            _STASH_PUSH.search(line)
            and any(
                _under(here, r) or any(_under(p, r) for p in cmd.paths(line, here))
                for r in roots
            )
            for cmd in stashing
            for line, here, _ in cmd.line_cwds
        )
        return by_line or any(
            _STASH_PUSH.search(part)
            and any(
                _under(here, r) or any(_under(p, r) for p in cmd.paths(part, here))
                for r in roots
            )
            for cmd in stashing
            for split in _SPLITS
            for part, here in cmd.part_cwds(split)
        )


def _stamp(value) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def own_work(transcripts: Iterable[str | Path]) -> OwnWork:
    """The session's own acts, read from its tool *calls* in these transcripts (the main
    one and its subagents'). Raises ``OSError`` when the first cannot be read."""
    # what was not there at the last read may be now, or be a link
    _is_dir.cache_clear()
    _real_folder.cache_clear()
    _worktree_since.cache_clear()
    written: set[str] = set()
    lines: dict[str, tuple[frozenset, frozenset] | None] = {}
    commands: list[Command] = []
    cwds: set[str] = set()
    names: list[str] = []
    home = ""
    resolved: dict = {}  # one word is resolved once, for every command that holds it
    called: dict[
        str, int
    ] = {}  # tool call id, or its task's -> its place in ``commands``
    notices: list[tuple[str, float]] = []  # a task or call that ended, and when
    ended: dict[int, float] = {}  # that place -> when its result came back
    lost: set[int] = set()  # the places of the commands a `cd` failed in
    for i, file in enumerate(transcripts):
        first = len(commands)
        try:
            f = Path(file).open(encoding="utf-8", errors="replace")  # noqa: SIM115 -- closed by the with below
        except OSError:
            if i == 0:
                raise
            continue
        with f:
            for line in f:
                noticed = "<task-notification" in line
                if not noticed and '"tool_use"' not in line and '"cwd"' not in line:
                    continue
                try:
                    record = jsonl.loads(line.encode())  # its quick way is bytes
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                if noticed:
                    when = _stamp(record.get("timestamp"))
                    notices += [(task, when) for task in ended_tasks(record)]
                cwd = record.get("cwd") if isinstance(record.get("cwd"), str) else ""
                if cwd:
                    cwd = _real_folder(cwd)
                    cwds.add(cwd)
                    if i == 0 and not home:
                        home = cwd
                message = record.get("message")
                content = message.get("content") if isinstance(message, dict) else None
                for c in content if isinstance(content, list) else ():
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") == "tool_result":
                        # its time, the id of the task it left running, and whether a
                        # `cd` in it failed; never else what it says
                        place = called.get(str(c.get("tool_use_id") or ""))
                        if place is not None and place not in ended:
                            ended[place] = _stamp(record.get("timestamp"))
                            if "cd:" in line and _CD_FAILED.search(str(c.get("content"))):
                                lost.add(place)
                            if commands[place].background and (
                                task := started_task(c.get("content"))
                            ):
                                called.setdefault(task, place)
                        continue
                    if c.get("type") != "tool_use":
                        continue
                    tool, given = str(c.get("name") or ""), c.get("input")
                    if not isinstance(given, dict):
                        continue
                    if tool not in READ_ONLY_TOOLS:
                        for key in ("file_path", "notebook_path"):
                            if isinstance(given.get(key), str) and given[key]:
                                where = _resolve(given[key], cwd)
                                if where:
                                    written.add(where)
                                    said = _edit_lines(tool, given)
                                    lines[where] = _both(said, lines.get(where, said))
                    if isinstance(given.get("command"), str):
                        # A record without a time (a copy some record types carry) ran
                        # when the one before it did: transcripts are in order.
                        at = _stamp(record.get("timestamp")) or (
                            commands[-1].at if len(commands) > first else 0.0
                        )
                        if c.get("id"):
                            called.setdefault(str(c["id"]), len(commands))
                        commands.append(
                            Command(
                                given["command"],
                                cwd,
                                at,
                                background=given.get("run_in_background")
                                in (True, "true")
                                or bool(_DETACHED.search(given["command"])),
                                resolved=resolved,
                            )
                        )
                    if tool == "EnterWorktree" and isinstance(given.get("name"), str):
                        names += [given["name"], f"worktree-{given['name']}"]
        mine = commands[first:]
        for k, cmd in enumerate(mine):
            later = next((c.at for c in mine[k + 1 :] if c.at >= cmd.at), 0.0)
            # a command's window ends at the next call, and never more than LAST_WINDOW
            # after it: a long wait between two calls is not a long write (#663)
            end = (
                min(later or float("inf"), cmd.at + LAST_WINDOW)
                if cmd.at and not cmd.background
                else (later or float("inf"))
            )
            done = ended.get(first + k, 0.0)
            # calls made side by side start together: the next one ends nothing while
            # this one's own result is still to come
            end = max(end, done)
            commands[first + k] = Command(
                cmd.text,
                cmd.cwd,
                cmd.at,
                end,
                background=cmd.background,
                ended=done,
                cd_failed=first + k in lost,
                resolved=resolved,
            )
    for task, when in notices:
        # what went on in the background may have written until its end was told, however
        # many calls came in between (#781)
        place = called.get(task)
        if place is not None and when > commands[place].ended:
            cmd = commands[place]
            commands[place] = replace(
                cmd, until=max(cmd.until, when), background=True, ended=when
            )
    names += [name for cmd in commands for name in _names_looped(cmd)]
    told = [one for cmd in commands for one in _spelled(cmd)]
    told, now_at = _where_moved(told)
    for path in list(written):
        for new in now_at(path):
            written.add(new)
            if path in lines:
                lines[new] = _both(lines[path], lines.get(new, lines[path]))
    cwds |= {new for cwd in cwds for new in now_at(cwd)}
    if home and not _is_dir(home):
        home = next(filter(_is_dir, now_at(home)), home)
    return OwnWork(
        frozenset(written),
        tuple(told),
        frozenset(cwds),
        tuple(names),
        home,
        tuple(sorted(lines.items(), key=lambda kv: kv[0])),
    )


def _both(one: tuple | None, other: tuple | None) -> tuple | None:
    """The lines two edits of one file took and gave; ``None`` when one is not known."""
    if one is None or other is None:
        return None
    return one[0] | other[0], one[1] | other[1]


def _spelled(cmd: Command) -> list[Command]:
    """``cmd`` and its other spellings (:mod:`crowsnest.spellings`), which ran when and
    where it did. Every question of :class:`OwnWork` asks whether *any* command did
    something, so a spelling can only add."""
    asked = {"cwd": cmd.cwd, "may_look": lambda f: not _apart(f)}
    try:
        others = spellings(cmd.text, **asked)
    except RuntimeError as exc:  # too many to put in, and none is left out in silence
        looked_in = _names_in_places(cmd.text) if surely_only_looks(cmd.text) else None
        if looked_in is None:
            raise _too_much(cmd, exc) from None
        # it did nothing in the folders it looked in, but a later command may have
        try:
            most = max(_MOST_LOOKED_AT // len(cmd.text), MAX_SPELLINGS)
            others = spellings(cmd.text, **asked, most=most, every=True)
        except RuntimeError as more:
            raise _too_much(cmd, more) from None
        if any(looked_in & _used_names(text) for text in others):
            raise _too_much(cmd, exc) from None  # a folder is not written out
    if not others:
        return [cmd]
    put_in = not any(_USED_NAME.search(text) for text in others)
    return [
        replace(cmd, spelled=put_in and bool(_USED_NAME.search(cmd.text))),
        *(replace(cmd, text=text, respelled=True) for text in others),
    ]


def _too_much(cmd: Command, exc: RuntimeError) -> RuntimeError:
    """``exc`` with which command it was, none of its text, and the way on."""
    when = datetime.fromtimestamp(cmd.at, timezone.utc) if cmd.at else None
    return RuntimeError(
        f"{exc}{f', at {when:%Y-%m-%dT%H:%M:%SZ}' if when else ''} in"
        f" {cmd.cwd or 'an unknown folder'}; whoever has read the session can close"
        " it with --verified"
    )


def _names_looped(cmd: Command) -> list[str]:
    """The words a long loop of ``cmd`` acts on, one for each of its values
    (:func:`crowsnest.spellings.long_words`): ``git branch fix-$n`` names them all."""
    if "$" not in cmd.text:
        return []
    acting = {part for part in _branch_parts(cmd.text) if "$" in part}
    try:
        return long_words(cmd.text, acting, cwd=cmd.cwd, may_look=lambda f: not _apart(f))
    except RuntimeError as exc:
        raise _too_much(cmd, exc) from None


#: What opens a part and only says when it runs: ``do``, ``then``, ``if``.
_RUNS_WHEN = re.compile(
    r"(?:\s*(?:[({!]|(?:do|then|else|elif|if|while|until)(?![\w-])))+"
)

#: A part that does nothing in a folder it names: a loop's list, a test, a text printed.
_ONLY_SAYS = re.compile(
    r"\s*(?:for\s+\w+\s+in\b.*|(?:done|fi|esac|continue|break|true|:|[)}])\W*"
    r"|(?:\[{1,2}|test|echo|printf)(?![\w-])[^>`$]*)",
    re.DOTALL,
)
#: A value taken from a command, which is judged as the command it is.
_TAKEN = re.compile(r"\s*\w+=[\"']?\$\(([^()]*)\)[\"']?\s*")


def _looped(part: str) -> str:
    """What ``part`` of a spelled out loop does; ``""`` when it only says or asks.

    >>> _looped(' do git -C /x/b status'), _looped('b=$(git -C /x/b log -1)')
    (' git -C /x/b status', 'git -C /x/b log -1')
    >>> _looped('for w in /x/a /x/b'), _looped('do echo "== /x/b"'), _looped(' done')
    ('', '', '')
    >>> _looped('do echo "$(make)"'), _looped('echo hi > /x/b/f')
    (' echo "$(make)"', 'echo hi > /x/b/f')
    """
    if opened := _RUNS_WHEN.match(part):
        part = part[opened.end() :]
    if taken := _TAKEN.fullmatch(part):
        part = taken.group(1)
    return "" if _ONLY_SAYS.fullmatch(_QUIET.sub("", part)) else part


#: A variable in a command, but for the two :func:`_expanded` reads.
_USED_NAME = re.compile(r"\$\{?(?!(?:HOME|PP)\b)[A-Za-z_(]")

#: A part that gives a folder another name: ``mv b bb``, ``git worktree move w1 w2``.
_RENAMES = re.compile(
    r"\s*(?:git\s+(?:-C\s+(\S+)\s+)?(?:worktree\s+move|mv)|mv)\s+(?:-\S+\s+)*"
    r"([^\s;&|()]+)\s+([^\s;&|()]+)\s*$"
)


def _where_moved(
    commands: Sequence[Command],
) -> tuple[list[Command], Callable[[str], list[str]]]:
    """The commands, those that ran in or named a folder the session renamed since once
    more as if it had its new name then; and ``now_at(path)``, the other names a path has
    had since (the last one is where it is)."""
    said: list[tuple[float, str, str, bool]] = []
    for cmd in commands:
        if not _RENAMING.search(cmd.text):
            continue
        for part, here in cmd.part_cwds():
            if not (found := _RENAMES.match(part)):
                continue
            at, old, new = (w and w.strip("'\"") for w in found.groups())
            here = (at and cmd._resolve(at, here)) or here
            into = new.endswith("/")
            old, new = cmd._resolve(old, here), cmd._resolve(new, here)
            if old and new and old != new and not _is_dir(old):  # else it is there again
                said.append((cmd.at, old, new, into))
    if not said:
        return list(commands), lambda path: []
    # `mv x y` puts x inside y where y is a folder: is one now, or was when it moved on
    folders: set[str] = set()
    for _ in said:  # and what was moved to such a one may have been one too
        found = {o for _, o, new, into in said if into or new in folders or _is_dir(new)}
        if found == folders:
            break
        folders = found
    moves: dict[tuple[float, str, tuple[str, ...]], None] = {}
    for at, old, new, into in said:
        inside = into or new in folders or _is_dir(new)
        within = (os.path.join(new, os.path.basename(old)),) if inside else ()
        moves[at, old, (new, *within)] = None

    def followed(path: str, since: float, *, once: bool) -> dict[str, None]:
        names = {path: None}
        for at, old, news in moves:
            gone = [p for p in names if at >= since and _under(p, old)]
            names |= {new + p[len(old) :]: None for p in gone for new in news}
            if once:  # it is there no more: a later move is of another one
                names = {p: None for p in names if p not in gone}
            if len(names) > MAX_FOLDERS:
                break
        return names

    def now_at(path: str, *, since: float = 0.0) -> list[str]:
        names = followed(path, since, once=False)
        if len(names) > MAX_FOLDERS:  # one temporary file, moved to many places in turn
            names = followed(path, since, once=True)
        if len(names) > MAX_FOLDERS:
            raise RuntimeError(f"{path} may be in over {MAX_FOLDERS} places since")
        return [p for p in names if p != path and os.path.lexists(p)]

    last: dict[str, float] = {}
    for at, old, _ in moves:
        last[old] = max(at, last.get(old, 0.0))
    named_in = re.compile("|".join(map(re.escape, sorted(last, reverse=True))))
    out = []
    for cmd in commands:
        out.append(cmd)
        near = {*named_in.findall(cmd.text), cmd.cwd, *cmd._commits_from, *cmd.paths()}
        above = {os.sep.join(steps) for p in near for steps in _steps(p)}
        for old in sorted(f for f in above & last.keys() if last[f] >= cmd.at):
            for new in now_at(old, since=cmd.at):
                cwd = new + cmd.cwd[len(old) :] if _under(cmd.cwd, old) else cmd.cwd
                text = cmd.text.replace(old, new.replace(" ", HIDDEN_SPACE))
                if (text, cwd) != (cmd.text, cmd.cwd):
                    out.append(replace(cmd, text=text, cwd=cwd))
    return out, now_at


def _steps(path: str) -> Iterator[list[str]]:
    """``path`` and each folder above it, as their names."""
    names = path.split(os.sep)
    return (names[:n] for n in range(2, len(names) + 1))


#: What a command that holds a :data:`_RENAMES` part has in it.
_RENAMING = re.compile(r"\bmv\s|\bworktree\s+move\s")


def _flat(text: str) -> str:
    return " ".join(str(text or "").split())


def wrote_words_at(
    transcript: str | Path,
    path: str | Path,
    words: str,
    *,
    field_of: Callable[[str], str] | None = None,
) -> float:
    """When the session last *wrote* ``words`` (``label: value``) as the file's
    ``label`` field: the time of its latest ``Edit`` or ``MultiEdit`` of the file that
    succeeded and, applied to the file as its result recorded it (``originalFile``),
    turned the file's one first-column ``label:`` line (the field, as the ledger's parser
    reads it) from something else into ``words``, changing that line itself (#611). ``0.0`` when none did (#583).

    A ledger's ``state`` written by hand has no stamp of its own; this is the one
    evidence trusted for when it was written. Nothing else dates it, since a call that
    merely carries the words would date an older ``done`` as new and the reaper would
    close the session: a ``Write`` or a shell redirect may keep the line while adding a
    note, a shell line may only read it or write something beside it, and an edit is
    judged on the whole file, never on its strings alone (a note's ``state:`` looks like
    the field in an ``old_string``). An edit with no result, or an error, counts for
    nothing. A file with more than one first-column ``label:`` line now, or before the
    edit, dates nothing. A state written any other way stays undated and the session is
    kept, which is the safe way to be wrong. The latest such edit, since its time is a
    lower bound on when the words it holds now were written. Only the main transcript.
    Raises ``OSError`` when a file cannot be read, so the caller keeps the session.

    ``field_of`` reads the field's value from a file's text, as its real reader does
    (the guard passes :func:`crowsnest.ledger.field_value`, so ``state:done`` and
    ``state: done`` are one value); the default reads the one first-column line. Each
    call is read from the first ``assistant`` record that carries it and its result from
    the first ``user`` record: Claude Code also writes copies of both (``api-request-blob``
    records) with no time and no recorded file, and a copy must never stand for the call.
    """
    target = os.path.realpath(str(path))
    name = os.path.basename(target)
    needle = _flat(words)
    label = needle.partition(":")[0].strip()
    if not needle or ":" not in needle or not label:
        return 0.0
    field = re.compile(rf"(?m)^{re.escape(label)}:")
    if len(field.findall(Path(path).read_text(encoding="utf-8"))) != 1:
        return 0.0
    value = _flat(needle.partition(":")[2])
    field_of = field_of or _first_column_value(field)
    edits: dict[str, tuple[float, Mapping]] = {}  # tool_use id -> (time, input)
    results: dict[str, Any] = {}  # tool_use id -> its recorded result, or None: error
    with Path(transcript).open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"tool_result"' not in line and (
                name not in line or '"tool_use"' not in line
            ):
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            cwd = record.get("cwd") if isinstance(record.get("cwd"), str) else ""
            kind = record.get("type")
            message = record.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            for c in content if isinstance(content, list) else ():
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "tool_result" and kind == "user":
                    ok = not c.get("is_error")
                    results.setdefault(
                        str(c.get("tool_use_id")),
                        record.get("toolUseResult") if ok else None,
                    )
                    continue
                if c.get("type") != "tool_use" or c.get("name") not in EDITS:
                    continue
                if kind != "assistant" or not record.get("timestamp"):
                    continue
                given = c.get("input")
                if not isinstance(given, dict):
                    continue
                where = given.get("file_path")
                if isinstance(where, str) and _resolve(where, cwd) == target:
                    edits.setdefault(
                        str(c.get("id")), (_stamp(record.get("timestamp")), given)
                    )
    return max(
        (
            at
            for call, (at, given) in edits.items()
            if _sets_field(results.get(call), given, value, field, field_of)
        ),
        default=0.0,
    )


def _first_column_value(field: re.Pattern) -> Callable[[str], str]:
    """A reader of the value on the one ``field`` line of a text (``""`` if not one)."""

    def value_of(text: str) -> str:
        lines = [m for m in field.finditer(text)]
        if len(lines) != 1:
            return ""
        end = text.find("\n", lines[0].end())
        return text[lines[0].end() : None if end < 0 else end].strip()

    return value_of


#: The tools whose recorded result carries the file before the edit (``originalFile``).
EDITS = ("Edit", "MultiEdit")


def _sets_field(
    result: Any,
    given: Mapping,
    value: str,
    field: re.Pattern,
    field_of: Callable[[str], str],
) -> bool:
    """Did this edit, applied to the file it recorded, turn the one ``field`` line's
    value (read by ``field_of``) into ``value``? Anything it cannot replay is no."""
    if not isinstance(result, dict) or not isinstance(result.get("originalFile"), str):
        return False
    edits = given.get("edits") if isinstance(given.get("edits"), list) else [given]
    before = after = result["originalFile"].replace("\r\n", "\n")
    for e in edits:
        if not isinstance(e, dict) or e.get("replace_all"):
            return False
        old, new = e.get("old_string"), e.get("new_string")
        if not isinstance(old, str) or not isinstance(new, str) or not old:
            return False
        old, new = old.replace("\r\n", "\n"), new.replace("\r\n", "\n")
        if after.count(old) != 1:
            return False
        after = after.replace(old, new, 1)
    return (
        len(field.findall(before)) == 1
        and len(field.findall(after)) == 1
        # the field's own line changed: an edit of a continuation line alone (deleting
        # a note under it, or the next field's label so its bullet joins the value)
        # changes what the reader reads without writing the words (#611)
        and _field_line(field, before).rstrip() != _field_line(field, after).rstrip()
        and _flat(field_of(before)) != value
        and _flat(field_of(after)) == value
    )


def _field_line(field: re.Pattern, text: str) -> str:
    """The whole first-column line the one ``field`` match starts (``""`` if none)."""
    found = field.search(text)
    if found is None:
        return ""
    end = text.find("\n", found.start())
    return text[found.start() : None if end < 0 else end]


# --------------------------------------------------------------------------------------
# Whether a ref has landed


def _slug(repo: Path, git: Callable) -> str:
    try:
        url = git(["remote", "get-url", "origin"], cwd=repo).strip()
    except (RuntimeError, OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url)
    return f"{m.group(1)}/{m.group(2)}" if m else ""


def gh_prs(slug: str, branch: str) -> list[dict]:
    """The pull requests whose head branch is ``branch``, any state, from the ``gh`` CLI:
    ``[{state, headRefOid, headRepositoryOwner, baseRefName, isDraft, title, body}]``. ``[]`` when
    ``gh`` cannot answer, which credits nothing."""
    if not slug or not shutil.which("gh"):
        return []
    fields = "state,headRefOid,headRepositoryOwner,baseRefName,isDraft,title,body"
    argv = [
        "gh", "pr", "list", "-R", slug, "--head", branch, "--state", "all",
        "--limit", "50", "--json", fields,
    ]  # fmt: skip
    try:
        done = subprocess.run(
            argv, capture_output=True, text=True, timeout=30, check=False
        )
        found = json.loads(done.stdout or "[]") if done.returncode == 0 else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return [p for p in found if isinstance(p, dict)] if isinstance(found, list) else []


def is_held(pr: Mapping) -> bool:
    """Is this open pull request parked on purpose: a draft, or a stated hold?"""
    if str(pr.get("state", "")).upper() != "OPEN":
        return False
    return bool(
        pr.get("isDraft")
        or _HELD_LINE.search(str(pr.get("body") or ""))
        or _HELD_TITLE.search(str(pr.get("title") or ""))
    )


def _from(pr: Mapping, owner: str) -> bool:
    """Is the pull request's head in ``owner``'s repository (not a fork's same name)?
    Unknown owners pass: a lookup that names none is the caller's own."""
    head = pr.get("headRepositoryOwner")
    login = head.get("login") if isinstance(head, Mapping) else head
    return not login or not owner or str(login).lower() == owner.lower()


def _pulls(repo: Path, branch: str, *, prs, git, memo) -> tuple[str, list[dict]]:
    """The repository's ``owner/name``, and the pull requests of ``branch``."""
    slug_key = ("slug", str(repo))
    if slug_key not in memo:
        memo[slug_key] = _slug(repo, git)
    key = ("prs", str(repo), branch)
    if key not in memo:
        memo[key] = prs(memo[slug_key], branch)
    return memo[slug_key], memo[key]


def standing(
    repo: Path,
    rev: str,
    branch: str,
    *,
    is_landed: Callable[[Path, str], bool],
    prs: Callable[[str, str], list[dict]],
    git: Callable,
    memo: MutableMapping | None = None,
    defaults: Iterable[str] = DEFAULT_BRANCHES,
) -> str | None:
    """``"landed"``, ``"held"``, or ``None`` (unlanded) for ``rev``, the tip of ``branch``
    (``""`` for a detached HEAD, which only ancestry can land).

    Landed: an ancestor of a default branch, or the head of a merged pull request. Held:
    the head of an open pull request that is a draft or states its hold -- the pull
    request must carry this very tip, or local commits past it would hide behind it, and
    a hold must come from this repository, not a fork. A merged pull request counts only
    into a default branch: one merged into a stacked
    branch never reached main (the rule priv#443 uses too). A held pull request whose
    head is another commit holds this tip only when the two carry the same change
    (:func:`_same_change`): the branch was rebased here and not pushed again.
    """
    if is_landed(repo, rev):
        return "landed"
    if not branch:
        return None
    memo = {} if memo is None else memo
    slug, pulls = _pulls(repo, branch, prs=prs, git=git, memo=memo)
    tip = git(["rev-parse", rev], cwd=repo).strip()
    owner = slug.partition("/")[0]
    at_tip = [p for p in pulls if p.get("headRefOid") == tip]
    # Merged at this very commit into a default branch: its commits are on main, whoever's
    # fork the pull request came from. A hold is a promise about this repository's branch,
    # so a fork's same-named draft holds nothing.
    if any(
        str(p.get("state", "")).upper() == "MERGED"
        and (not p.get("baseRefName") or p["baseRefName"] in set(defaults))
        for p in at_tip
    ):
        return "landed"
    if any(is_held(p) and _from(p, owner) for p in at_tip):
        return "held"
    rebased = {
        str(p["headRefOid"])
        for p in pulls
        if p.get("headRefOid") and p["headRefOid"] != tip
        if is_held(p) and _from(p, owner)
    }
    if any(_same_change(repo, tip, head, git=git, defaults=defaults) for head in rebased):
        return "held"
    return None


def _same_change(
    repo: Path, rev: str, head: str, *, git: Callable, defaults: Iterable[str]
) -> bool:
    """Is ``rev`` exactly ``head``'s change, replayed where ``rev`` leaves the default
    branch? What a branch rebased onto a newer default branch and not pushed again looks
    like beside its pull request's head.

    Trees, never diff text: ``git merge-tree`` applies the pull request's own change
    (from where ``head`` leaves the default branch) onto where ``rev`` leaves it, and
    the result must be ``rev``'s tree to the byte. A line moved, a binary changed, one
    edit more or less, all differ. Any doubt is ``False``, which keeps the session: no
    single remote default branch, ``head`` not in this repository, a replay that
    conflicts, a git too old for ``merge-tree --merge-base`` (2.40), any failing call.
    """
    names = set(defaults)
    try:
        refs = git(["for-each-ref", "--format=%(refname)", "refs/remotes"], cwd=repo)
        bases = [
            r
            for r in refs.split()
            if r.rsplit("/", 1)[-1] in names and not r.endswith("/HEAD")
        ]
        if len(bases) != 1:
            return False
        base = bases[0]
        git(["cat-file", "-e", f"{head}^{{commit}}"], cwd=repo)
        fork_rev = git(["merge-base", base, rev], cwd=repo).strip()
        fork_head = git(["merge-base", base, head], cwd=repo).strip()
        replayed = git(
            ["merge-tree", "--write-tree", f"--merge-base={fork_head}", fork_rev, head],
            cwd=repo,
        ).split()
        tree = git(["rev-parse", f"{rev}^{{tree}}"], cwd=repo).strip()
        return bool(replayed) and replayed[0] == tree
    except Exception:  # noqa: BLE001 -- doubt keeps the session
        return False


# --------------------------------------------------------------------------------------
# The session's own unlanded work


#: The letters of a ``git status`` code for a path that was not there before: untracked,
#: added, renamed or copied to.
_CAME = frozenset("?ARC")


def _porcelain_entries(status: str, root: str) -> Iterable[tuple[str, str]]:
    """``(path, two-letter status)`` of ``git status --porcelain -z`` (a rename's old
    path skipped), the path as git names it: a link is itself, not where it leads."""
    entries = status.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        if entry[0] in "RC":
            i += 1  # the next entry is the path it came from
        yield os.path.join(root, entry[3:]), entry[:2]


#: How many files :func:`_newest_change` looks at before it gives up (doubt keeps): a
#: folder with a ``node_modules`` in it holds tens of thousands.
MAX_LOOKED = 100_000
#: How long before the session began the last change must be: a disk may keep whole
#: seconds, and its clock may lag the one a transcript is dated by.
BEFORE_SLACK_S = 2.0


def _newest_change(path: str) -> float:
    """When ``path``, or anything in the folder it is, last changed by its ctime;
    infinity when that cannot be told.

    The ctime and not the mtime: writing, moving, copying, unpacking, linking, a
    ``chmod`` and ``touch -t`` all set it to the present, and nothing sets it back. A
    file moved out of a folder, or deleted in it, sets the folder's."""
    newest, looked = 0.0, 0
    stack = [path]
    try:
        while stack:
            here = stack.pop()
            seen = os.lstat(here)
            newest = max(newest, seen.st_ctime)
            looked += 1
            if looked > MAX_LOOKED:
                return math.inf
            if stat.S_ISDIR(seen.st_mode):
                stack += [os.path.join(here, name) for name in os.listdir(here)]
    except OSError:
        return math.inf
    return newest


def _was_there(run, at: str, code: str, since: float, *, root: str) -> bool:
    """Was the untracked path ``at`` there, just as it is, before the session began
    (``since``)? Then nothing in it is the session's, whatever its commands name: a line
    that makes a folder and lists another one names both, and a folder of old build
    output in a shared checkout kept every session that had listed it. Only for ``??``:
    a tracked file's change is also a change of what HEAD and the index hold. A path that
    cannot be read, or holds too much to look through, was not (doubt keeps).

    A folder moved into the checkout takes its files along with their old ctimes, and
    once some of it is committed git lists the rest file by file: so the folders between
    ``root`` and ``at`` must be as old too. A file the session only made untracked again
    (``git reset`` over a commit from before it) is let go: its content is not its own."""
    if code != "??" or os.name == "nt":  # Windows: st_ctime is the time of creation
        return False
    key = ("newest-change", at)  # once per run: every session that named it asks
    if key not in run.memo:
        newest = _newest_change(at)
        above = os.path.dirname(os.path.normpath(at))
        while newest < math.inf and above != root and _under(above, root):
            try:
                newest = max(newest, os.lstat(above).st_ctime)
            except OSError:
                newest = math.inf
            above = os.path.dirname(above)
        run.memo[key] = newest
    return run.memo[key] < since - BEFORE_SLACK_S


def _spells(path: str, others: Iterable[str]) -> bool:
    """Is one of ``others``, paths that fold as ``path`` does, this very place on the
    disk under another spelling? With nothing left at ``path`` to compare: yes, so that
    doubt keeps."""
    others = [w for w in others if w != path]
    if others and not os.path.lexists(path):
        return True
    for other in others:
        try:
            if os.path.samefile(other, path):
                return True
        except OSError:  # it is not there: the disk tells the two names apart
            continue
    return False


def _holds_one_of(path: str, named: Iterable[str]) -> bool:
    """Is one of ``named`` the file ``path``, or in the folder ``path``, under any
    spelling the disk takes for it (#743)?"""
    return _Paths(frozenset(named)).holds(path)


@functools.lru_cache(maxsize=65536)
def _folded(path: str) -> str:
    """``path`` as a disk that ignores letter case and how an accent is composed (macOS)
    tells it.

    >>> _folded("/w/Caf\\u00e9.py") == _folded("/w/cafe\\u0301.PY")
    True
    """
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", path).casefold())


def _its_dirt(run, work: OwnWork, path: str, code: str, wt: str) -> bool:
    """Is ``path``'s uncommitted change (``code``, its porcelain status) this session's?

    Judged by hunks (#641) only for a tracked file modified in the working tree alone
    (`` M``; a staged change, ``M `` or ``MM``, keeps) that its edit tools alone wrote,
    with every line they wrote known: then it is not the session's only when
    :meth:`OwnWork.owns_dirt` finds its change landed in HEAD and none of it in the
    diff. A shared registry file keeps other sessions' lines after this one's landed,
    and its path alone would keep this session for them. Anything else (a new, deleted,
    renamed or binary file, a mode change, a file a shell command may have written) is
    the session's, as the path rule says: keep on doubt.

    An untracked folder (``??``, which git reports whole) is the session's only when a
    file in it is (#615): a folder that holds other checkouts, such as a repository's
    worktree folder, is never one change, and naming a worktree there that is gone
    since does not make the others the session's. Each nested checkout is judged as a
    worktree of its own, where the session touched it."""
    if code == "??" and os.path.isdir(path):
        return _owns_a_file_in(run, work, path, wt)
    if code != " M" or not work.by_tools_only(path, root=wt):
        return True
    diff = run.ask(
        ["diff", "HEAD", "--no-color", "--no-ext-diff", "--no-textconv", "-U0", "--",
         path],
        cwd=wt,
    )  # fmt: skip
    plus, minus = [], []
    hunks = False
    for line in diff.splitlines():
        if line.startswith("@@"):
            hunks = True  # file headers ("+++ b/x") come before the first hunk only
            continue
        if not hunks:
            continue
        if line.startswith("+"):
            plus.append(line[1:])
        elif line.startswith("-"):
            minus.append(line[1:])
    if not plus and not minus:
        return True  # binary, or a mode change: nothing to read
    rel = os.path.relpath(path, wt) if os.path.isabs(path) else path

    def landed() -> BareText:  # once per run: every session that edited it asks (#698)
        key = ("bare", str(wt), rel)
        if key not in run.memo:
            blob = run.ask(["cat-file", "blob", f"HEAD:./{rel}"], cwd=wt)  # ./: from wt
            run.memo[key] = BareText(blob)
        return run.memo[key]

    return work.owns_dirt(path, plus, minus, landed=landed)


def _is_linked_worktree(folder: str) -> bool:
    """Is ``folder`` a linked worktree of some repository (its ``.git`` a file naming a
    git dir that holds ``commondir``)? Anything unreadable is not."""
    try:
        line = Path(folder, ".git").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return False
    if not line.startswith("gitdir:"):
        return False
    git_dir = Path(folder, line.removeprefix("gitdir:").strip())
    return (git_dir / "commondir").is_file()


def _owns_a_file_in(run, work: OwnWork, folder: str, wt: str) -> bool:
    """Is the untracked ``folder`` of the checkout at ``wt`` the session's, given that
    :meth:`OwnWork.wrote` says it wrote something in it (#615)?

    A folder holding no other checkout is, as before. One that holds other checkouts
    (``git status -uall`` lists each as ``dir/``, a repository's worktree folder say)
    is the session's only when a writing command named it or a folder above it inside
    the checkout (a ``cp -a`` or ``tar x`` into it keeps its files' old times), or when
    a file in it, beside those checkouts, is the session's. A command that ran in one
    of those checkouts does not make the others its own; each is judged as a checkout
    of its own where the session touched it."""
    rel = os.path.relpath(folder, wt)
    if rel == os.curdir or rel.startswith(os.pardir):
        return True  # a link out of the checkout: keep on doubt
    inside = run.ask(
        ["status", "--porcelain", "-z", "-uall", "--", f":(literal){rel}"], cwd=wt
    )
    entries = [e[3:] for e in inside.split("\0") if len(e) >= 4]
    if not any(raw.endswith("/") for raw in entries):
        return True  # no other checkout in it
    if work.named_by_a_write(folder, root=wt):
        return True
    nested = [
        os.path.realpath(os.path.join(wt, raw.rstrip("/")))
        for raw in entries
        if raw.endswith("/")
    ]
    if not all(_is_linked_worktree(n) for n in nested):
        return True  # a repository of its own (a script or a `make` can make one, a
        # submodule, a separate git dir), which nothing else may judge
    if work.writes_inside(nested):
        return True  # it wrote in one of them, maybe by a path no folder of it records
    files = [
        os.path.realpath(os.path.join(wt, raw))
        for raw in entries
        if not raw.endswith("/")
    ]
    return any(
        work.wrote(f, root=wt, came=True) or work.named_by_a_write(f, root=wt)
        for f in files
    )


#: How long a session waits for another's scan of a checkout they share, before it is
#: kept as "could not tell": longer than a scan may take, so only a stuck one gets there.
SCAN_WAIT_S = 30.0


@dataclass(frozen=True)
class _TimedOut:
    """A scan that outlasted its ``timeout``, as :meth:`_Run.ask` remembers it: for the
    whole run, so one run gives every scan the same limit."""

    after: float
    what: Any


def forget_timeouts(memo: MutableMapping) -> None:
    """Drop the scans that ran out of time from a run's ``memo``, so that a second try
    with a longer limit asks git again."""
    for key in [k for k, v in list(memo.items()) if isinstance(v, _TimedOut)]:
        memo.pop(key, None)


@dataclass
class _Run:
    """What :func:`own_unlanded` reads, with the git answers memoised per run."""

    git: Callable
    is_landed: Callable[[Path, str], bool]
    prs: Callable[[str, str], list[dict]]
    memo: MutableMapping = field(default_factory=dict)
    step: Callable[[str], None] | None = None
    wait: float | None = None  # for another session's scan; None: SCAN_WAIT_S

    def ask(self, args: Sequence[str], *, cwd) -> str:
        """git's answer, asked once per run: sessions checked at the same time that share
        a checkout wait for one scan of it instead of each starting its own (#642). A
        scan that timed out is not tried again by the next of them; another failure is."""
        key = ("git", str(cwd), tuple(args))
        if key not in self.memo:
            asking = self.memo.setdefault(("asking", key), threading.Lock())
            if not asking.acquire(blocking=False):
                scan = f"git {args[0]} in {cwd}, which another session asked for"
                if self.step:  # a timeout names what it waited on
                    self.step(scan)
                wait = SCAN_WAIT_S if self.wait is None else self.wait
                if not asking.acquire(timeout=wait):
                    raise subprocess.TimeoutExpired(scan, wait)
            try:
                if key not in self.memo:
                    try:
                        self.memo[key] = self.git(list(args), cwd=cwd)
                    except subprocess.TimeoutExpired as exc:
                        self.memo[key] = _TimedOut(exc.timeout, exc.cmd)
            finally:
                asking.release()
        found = self.memo[key]
        if isinstance(found, _TimedOut):
            # a new one each time: one kept and raised again holds every caller's frames
            raise subprocess.TimeoutExpired(found.what, found.after)
        return found

    def standing(self, repo: Path, rev: str, branch: str) -> str | None:
        return standing(
            repo, rev, branch, is_landed=self.is_landed, prs=self.prs,
            git=self.git, memo=self.memo, defaults=self.defaults(repo),
        )  # fmt: skip

    def pulls(self, repo: Path, branch: str) -> list[dict]:
        """The pull requests of ``branch``, looked up once per run."""
        return _pulls(repo, branch, prs=self.prs, git=self.git, memo=self.memo)[1]

    def refs(self, repo: Path) -> dict[str, str]:
        """``{ref: the ref it points at, "" for none}`` of every branch, here and on the
        remotes: listed once per repository."""
        listed = self.ask(
            ["for-each-ref", "--format=%(refname)%09%(symref)", "refs/heads",
             "refs/remotes"], cwd=repo,
        )  # fmt: skip
        return dict(line.partition("\t")[::2] for line in listed.splitlines())

    def defaults(self, repo: Path) -> frozenset[str]:
        """The remote's default branch names, else :data:`DEFAULT_BRANCHES`."""
        key = ("defaults", str(repo))
        if key not in self.memo:
            heads = {
                target.rsplit("/", 1)[-1]
                for ref, target in self.refs(repo).items()
                if ref.startswith("refs/remotes/") and ref.endswith("/HEAD") and target
            }
            self.memo[key] = frozenset(heads & set(DEFAULT_BRANCHES) or DEFAULT_BRANCHES)
        return self.memo[key]


def _worktree_entries(text: str) -> list[tuple[str, str, str, bool]]:
    """``(path, HEAD, branch, prunable)`` from ``git worktree list --porcelain``."""
    out = []
    for block in text.split("\n\n"):
        lines = block.splitlines()
        if not lines or not lines[0].startswith("worktree "):
            continue

        def field_of(prefix: str, lines: list[str] = lines) -> str:
            return next(
                (ln.removeprefix(prefix) for ln in lines if ln.startswith(prefix)), ""
            )

        prunable = any(ln == "prunable" or ln.startswith("prunable ") for ln in lines)
        out.append(
            (
                lines[0].removeprefix("worktree "),
                field_of("HEAD "),
                field_of("branch refs/heads/"),
                prunable,
            )
        )
    return out


#: What the reflog says of an entry that made a commit; a fast-forward made none.
_MADE = re.compile(
    r"((?:commit|cherry-pick|am|revert)\b|(?:merge|rebase|pull)\b(?!.*Fast-forward))"
)
#: ... and the ones that alone are a trial of what other branches hold, not work.
_TRIALS = frozenset({"merge", "pull"})
#: ... and which command says so, where it is not the one of that name.
_SAYS_COMMIT = re.compile(r"\bcommit\b|--continue\b|\bnpm\s+version\b|\bcz\s")
_SAYS_REBASE = re.compile(r"\brebase\b|--continue\b")
#: ... and of one where HEAD left a commit no branch held.
_LEFT_DETACHED = re.compile(r"checkout: moving from [0-9a-f]{40,64} to ")


@dataclass(frozen=True)
class _Moves:
    """What the reflogs of a repository say, newest first (:func:`_moves`)."""

    #: ``branch -> [(when, commit, verb)]`` of the commits made on it.
    made: Mapping[str, Sequence[tuple[float, str, str]]]
    #: ``commit -> worktrees`` it was made in, of those still there.
    places: Mapping[str, frozenset[str]]
    #: ``(worktree, commit left, [(when, commit, verb)] made there on a detached HEAD,
    #: whether HEAD took that commit along to a branch)``.
    left: Sequence[tuple[str, str, Sequence[tuple[float, str, str]], bool]]


def _moves(run: _Run, repo: Path) -> _Moves:
    """The commits each branch and each worktree's HEAD got, from the reflogs (#781): a
    commit on a branch whose name a command computed, or that ``gh pr checkout`` chose, is
    named by no command, and one on a detached HEAD by no branch. Read once per run."""
    key = ("moves", str(repo))
    if key in run.memo:
        return run.memo[key]
    text = run.ask(
        ["log", "-g", "--all", "--date=unix", "--format=%H%x09%gD%x09%gs"], cwd=repo
    )
    logs: dict[str, list[tuple[float, str, str]]] = {}
    for line in text.splitlines():
        commit, _, rest = line.partition("\t")
        ref, _, said = rest.partition("\t")
        ref, _, when = ref.rpartition("@{")
        if ref and when.rstrip("}").isdigit():
            logs.setdefault(ref, []).append((float(when.rstrip("}")), commit, said))
    made: dict[str, list[tuple[float, str, str]]] = {}
    places: dict[str, set[str]] = {}
    left = []
    for ref, entries in logs.items():
        if ref.startswith("refs/heads/"):
            made[ref.removeprefix("refs/heads/")] = [
                (when, commit, verb.group(1))
                for when, commit, said in entries
                if (verb := _MADE.match(said))
            ]
            continue
        if ref != "HEAD" and not re.fullmatch(r"worktrees/[^/]+/HEAD", ref):
            continue
        place = _worktree_of(repo, ref)
        # the commit HEAD left, whether to a branch made there, and what was made before
        away, carried, here = "", False, []
        for k, (when, commit, said) in enumerate(entries):
            if verb := _MADE.match(said):
                places.setdefault(commit, set()).add(place)
                if away:
                    here.append((when, commit, verb.group(1)))
            if said.startswith("checkout: moving from "):
                left.append((place, away, here, carried))
                away, carried, here = "", False, []
                if _LEFT_DETACHED.match(said) and k + 1 < len(entries):
                    away = entries[k + 1][1]
                    carried = commit == away
        left.append((place, away, here, carried))
    left = [one for one in left if {v for *_, v in one[2]} - _TRIALS]
    found = _Moves(made, {c: frozenset(p) for c, p in places.items()}, left)
    run.memo[key] = found
    return found


#: The most commits :func:`_on_the_default` asks about, each a ``git merge-tree``.
_MAX_REPLAYED = 50


def _on_the_default(run: _Run, repo: Path, commit: str, names: Iterable[str]) -> bool:
    """Is all that ``commit`` holds on the default branch in another form? It is when each
    commit it has and that branch has not changes nothing there any more: what ``commit``
    is since that one's parent, merged into the branch, leaves its tree as it is (``git
    merge-tree``). Asked of each, so that a later commit that takes a part of a landed one
    back is still work. Or did a pull request from one of ``names`` merge with this commit
    in it? Any doubt is ``False``, which keeps the session: a conflict with what the branch
    got since, a git too old for ``merge-tree --merge-base`` (2.40), too many commits."""

    def ask(*args: str) -> str:
        try:
            return run.ask(args, cwd=repo)
        except subprocess.TimeoutExpired:
            raise
        except Exception:  # noqa: BLE001 -- doubt keeps the session
            return ""

    defaults = run.defaults(repo)
    listed = run.refs(repo).items()
    refs = {ref: to for ref, to in listed if ref.startswith("refs/remotes/")}
    # what a remote's HEAD points at, when one says so, as the reaper's own check has it
    bases = {to for to in refs.values() if to.rsplit("/", 1)[-1] in defaults} or {
        ref for ref in refs if ref.rsplit("/", 1)[-1] in defaults
    }
    for base in sorted(bases):
        tree = ask("rev-parse", f"{base}^{{tree}}").split()
        own = ask("rev-list", commit, "--not", base).split()
        if (
            tree
            and 0 < len(own) <= _MAX_REPLAYED
            and all(
                ask("merge-tree", "--write-tree", f"--merge-base={c}^", base, commit)
                .split()[:1] == tree
                for c in own
            )
        ):  # fmt: skip
            return True
    return any(
        str(p.get("state", "")).upper() == "MERGED"
        and (not p.get("baseRefName") or p["baseRefName"] in defaults)
        and (head := str(p.get("headRefOid") or ""))
        and commit in ask("rev-list", head, "--not", f"{commit}^@").split()
        for name in names
        for p in run.pulls(repo, name)
    )


def _says(command: Command, verb: str) -> bool:
    """Does the command hold what makes the reflog say ``verb``?"""
    if verb == "commit":
        return bool(_SAYS_COMMIT.search(command.text))
    if verb == "rebase":
        return bool(_SAYS_REBASE.search(command.text))
    return re.search(rf"\b{verb}\b", command.text) is not None


def _worktree_of(repo: Path, ref: str) -> str:
    """The worktree whose HEAD ``ref`` is, as a real path; ``""`` when it cannot be read."""
    if ref == "HEAD":
        return os.path.realpath(repo.parent) if repo.name == ".git" else ""
    try:
        said = (repo / ref).with_name("gitdir").read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return os.path.realpath(os.path.dirname(said)) if said else ""


def _as_git_names(folder: str) -> str:
    """The name git gives a worktree made in a folder called ``folder``, before the number
    it puts after one that is taken; the marks git keeps (``+``, ``@``) are dashes too, so
    git's own name is put through this before the two are compared."""
    return re.sub(r"[^\w.-]", "-", folder)


def _folders_named(made_as: str) -> frozenset[str]:
    """The folders (:func:`_as_git_names`) that a worktree git calls ``made_as`` may have
    been made in.

    >>> sorted(_folders_named("fix12")), sorted(_folders_named(""))
    (['fix', 'fix1', 'fix12'], [])
    >>> sorted(_folders_named("feat+x"))  # git keeps more marks than are told apart here
    ['feat-x']
    """
    made_as = _as_git_names(made_as)
    digits = len(made_as) - len(made_as.rstrip("0123456789"))
    names = (made_as[: len(made_as) - n] for n in range(digits + 1))
    return frozenset(filter(None, names))


def _worktree_names(repo: Path) -> dict[str, str]:
    """Git's own name for each linked worktree of ``repo``, by where it is now."""
    try:
        names = os.listdir(repo / "worktrees")
    except OSError:
        return {}
    return {_worktree_of(repo, f"worktrees/{n}/HEAD"): n for n in names}


def _unnamed_commits(
    run: _Run, work: OwnWork, repo: Path, *, branches: Collection[str], roots, name: str
) -> Iterator[str]:
    """Why commits the session made are not landed, where no command names what holds them
    (:func:`_moves`): on one of ``branches`` (those no command named), or left behind on a
    detached HEAD, where a branch that holds them now, or a pull request pushed from there,
    may land them."""
    # read only when a commit of its may have been made in a worktree that moved since
    made_as = _worktree_names(repo) if work.commits_in_gone else {}
    by_place = functools.cache(
        lambda place: (
            work.committing_in(place, beside=roots, made_as=made_as.get(place, ""))
            if place
            else work.committing_away()
        )
    )
    making = [c for place in ("", *roots) for c in by_place(place)]
    if not making:
        return
    moves = _moves(run, repo)
    begun = min(c.at for c in making) - CLOCK_SLACK

    def its(when: float, commit: str, verb: str) -> bool:
        # made while a command of its own ran that makes such a commit, and may have made
        # it there; no worktree says where: it is gone
        return when >= begun and any(
            c.ran_as((when,)) and _says(c, verb)
            for place in moves.places.get(commit) or ("",)
            for c in by_place(place)
        )

    for branch in sorted(branches):
        made = [m for m in moves.made.get(branch, ()) if m[2] not in _TRIALS]
        if any(its(*one) for one in made) and (
            run.standing(repo, f"refs/heads/{branch}", branch) is None
        ):
            yield f"commits it made on branch {branch} of {name} are not landed"
    for place, commit, made, carried in moves.left:
        if not any(its(*one) for one in made):
            continue
        holding = run.ask(
            ["for-each-ref", "--format=%(refname:short)", f"--contains={commit}",
             "refs/heads"], cwd=repo,
        ).split()  # fmt: skip
        if carried and not holding:
            continue  # the branch HEAD took it to was let go, or holds a later form of it
        if (
            run.standing(repo, commit, "") is None
            and all(run.standing(repo, f"refs/heads/{b}", b) is None for b in holding)
            and all(run.standing(repo, commit, b) is None for b in work.branches_made)
            and not _on_the_default(run, repo, commit, sorted(work.branches_made))
        ):
            yield (
                f"commits it made on a detached HEAD in {place or name} are not landed"
            )


def _git_dir(run: _Run, wt: str) -> Path:
    """The git folder of the worktree at ``wt``, read off its ``.git`` as git does: a
    folder, or a file that names one. Git is asked when it is neither."""
    at = Path(wt, ".git")
    try:
        if at.is_dir():
            found = at
        else:
            said = at.read_text(encoding="utf-8").removeprefix("gitdir:").strip()
            found = Path(wt, said)
        if (found / "HEAD").is_file():
            return found
    except (OSError, ValueError):
        pass
    return Path(run.ask(["rev-parse", "--absolute-git-dir"], cwd=wt).strip())


def _stash_since(git_dir: Path, since: float) -> bool:
    """Is an entry made at or after ``since`` still in the stash list (#663)? The stash's
    reflog (``logs/refs/stash``) holds one line per entry still there (``pop`` and
    ``drop`` take its line out), each stamped when it was made, so a ``git stash; <test>;
    git stash pop`` round trip leaves nothing, and older entries are someone else's. A
    line it cannot date counts; so does a log it cannot read, or a stash ref with no log
    to read (a reftable repository): doubt keeps."""
    log = git_dir / "logs" / "refs" / "stash"
    try:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return (git_dir / "refs" / "stash").exists() or (git_dir / "reftable").is_dir()
    except OSError:
        return True
    stamp = re.compile(r"> (\d+) [+-]\d{4}\t")
    for line in lines:
        found = stamp.search(line)
        if not found or int(found.group(1)) >= math.floor(since):
            return True
    return False


#: How far a reflog's last line may be from when the file was written, in seconds.
_WRITTEN_WITH = 5.0
#: How long before the session's beginning a reflog has to be silent, in seconds: the
#: transcript's clock and git's may differ.
_LOG_SLACK = 300.0


def _only_began_in(
    work: OwnWork, wt: str, branch: str, *, git_dir: Path, repo: Path, since: float
) -> bool:
    """Is the worktree only where commands began that made their commit elsewhere (``cd ../wt
    && git commit``, #840)? By the checkout itself, not the command line, which cannot tell
    where a script, a ``make`` target or an alias commits, nor when: its HEAD's reflog, and
    its branch's, say nothing since before the session began (``since``, or its first
    command). No where a log is missing, empty or cannot be read, or where a command named
    the worktree to act on it. A commit from before the session is not its own, also where
    it was asked to push it."""
    if work.named_to_commit_in(wt):
        return False
    logs = [git_dir / "logs" / "HEAD"]
    if branch:
        logs.append(repo / "logs" / "refs" / "heads" / branch)
    began = min([since, *(c.at for c in work.commands)])
    return began > 0 and all(_last_logged(log) < began - _LOG_SLACK for log in logs)


def _last_logged(log: Path) -> float:
    """When the reflog ``log`` last says something, as epoch seconds; infinite where that
    cannot be told. Its times are the committer's, which a command can set: only where they
    are in order, and the last is when the file was written, are they believed."""
    try:
        written = log.stat().st_mtime
        said = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return math.inf
    found = [re.search(r"> (\d+) [-+]\d{4}(?:\t|$)", line) for line in said]
    if not found or not all(found):
        return math.inf
    times = [float(m.group(1)) for m in found]
    if times != sorted(times) or abs(written - times[-1]) > _WRITTEN_WITH:
        return math.inf
    return times[-1]


def own_unlanded(
    work: OwnWork,
    checkouts: Mapping[str, Iterable[str]],
    *,
    since: float,
    git: Callable,
    is_landed: Callable[[Path, str], bool],
    prs: Callable[[str, str], list[dict]] = gh_prs,
    memo: MutableMapping | None = None,
    not_work: Sequence[str] | None = None,
    step: Callable[[str], None] | None = None,
    tool_homes: Sequence[str] | None = None,
    scan_wait: float | None = None,
) -> list[str]:
    """Why this session's *own* work in these checkouts is not landed; ``[]`` when all of
    it is, or is held. ``checkouts`` is ``{git common dir: worktree roots it touched}``.
    ``step(what)`` is told each checkout and worktree as it is begun (the reaper names
    the one a timeout caught, #558); git answers from ``memo`` call nothing else.

    ``git(args, cwd=)`` raises when git cannot answer, and so does this (the caller keeps
    the session). ``memo`` carries git and pull-request answers across sessions of one run,
    so a shared checkout is asked once. ``not_work`` are the folders whose checkouts'
    uncommitted state is an app's data (default :func:`data_roots`); ``tool_homes`` those
    whose uncommitted state is a package manager's (default :func:`tool_roots`), where
    only ``git status`` is skipped. ``scan_wait`` is how long to wait for a scan another
    session of the run asked for (default :data:`SCAN_WAIT_S`).
    """
    run = _Run(
        git=git,
        is_landed=is_landed,
        prs=prs,
        memo={} if memo is None else memo,
        step=step,
        wait=scan_wait,
    )
    roots = data_roots() if not_work is None else tuple(not_work)
    tools = tool_roots() if tool_homes is None else tuple(tool_homes)
    reasons: list[str] = []
    for common, touched in sorted(checkouts.items()):
        repo = Path(common)
        name = repo.parent.name if repo.name == ".git" else repo.name
        if step:
            step(
                f"listing the worktrees of {repo.parent if repo.name == '.git' else repo}"
            )
        entries = _worktree_entries(
            run.ask(["worktree", "list", "--porcelain"], cwd=repo)
        )
        defaults = run.defaults(repo)
        main_wt = os.path.realpath(entries[0][0]) if entries else ""
        judged = set()  # the branches of worktrees whose HEAD is the session's
        branch_of = {os.path.realpath(p): b for p, _, b, _ in entries}
        for wt in sorted({os.path.realpath(t) for t in touched}):
            if not Path(wt).is_dir():
                continue
            if step:
                step(f"checking its work in {wt}")
            git_dir = _git_dir(run, wt)
            busy = [m for m in _IN_PROGRESS if (git_dir / m).exists()]
            if busy:
                reasons.append(f"{busy[0]} in progress in {wt}")
            if any(_under(wt, r) for r in roots):
                continue  # an app's data: its state and commits are the app's
            if not any(_under(wt, r) for r in tools):  # a package manager's state
                status = run.ask(["status", "--porcelain", "-z"], cwd=wt)
                mine = [
                    p
                    for at, code in _porcelain_entries(status, wt)
                    if work.wrote(
                        p := os.path.realpath(at),
                        root=wt,
                        came=not _CAME.isdisjoint(code),
                    )
                    and _its_dirt(run, work, p, code, wt)
                    and not _was_there(run, at, code, since, root=wt)
                ]
                if mine:
                    reasons.append(f"its own uncommitted change in {wt}: {mine[0]}")
            branch = branch_of.get(wt, "")
            made = work.ran_in(wt) and (
                any(_under(w, wt) for w in work.written)
                or (
                    work.committed_in(wt)
                    and not _only_began_in(
                        work, wt, branch, git_dir=git_dir, repo=repo, since=since
                    )
                )
            )
            if branch in defaults:
                # Commits on main not pushed: the session's when it made commits or
                # edits here (a shared checkout's other users' commits are not).
                ours = made
            elif wt == main_wt:
                # A shared main checkout is left on its last user's branch: the HEAD is
                # this session's when it named the branch or made commits here.
                ours = work.names_branch(branch) or made
            else:
                # a linked worktree is the session's when it worked there, not when it
                # only looked (`ls`, `git status`, `git log`: #663)
                ours = work.worked_in(wt)
            if ours:
                judged.add(branch)
                head = run.ask(["rev-parse", "HEAD"], cwd=wt).strip()
                if run.standing(repo, head, "" if branch in defaults else branch) is None:
                    reasons.append(f"{wt}'s HEAD ({branch or 'detached'}) is not landed")
        worked = {os.path.realpath(t) for t in touched}
        # looked at above, or an app's data: a worktree the session only read is neither
        here = judged | {
            branch_of.get(wt, "") for wt in worked if any(_under(wt, r) for r in roots)
        }
        for path, head, branch, prunable in entries:
            # A worktree whose folder is gone is what `git worktree prune` drops -- unless
            # this session worked there and its HEAD is the only pointer to its commits.
            if (
                prunable
                and head
                and work.worked_in(path)
                and run.standing(repo, head, branch) is None
            ):
                reasons.append(f"{path} is gone, and its HEAD is not landed")
        heads = "refs/heads/"
        refs = [r.removeprefix(heads) for r in run.refs(repo) if r.startswith(heads)]
        for branch in refs:
            if branch in defaults or not work.names_branch(branch):
                continue
            if run.standing(repo, f"refs/heads/{branch}", branch) is None:
                reasons.append(f"its branch {branch} of {name} is not landed")
        unnamed = {
            b
            for b in refs
            if b not in defaults and b not in judged and not work.names_branch(b)
        }
        reached = [*sorted(worked), *(os.path.realpath(p) for p, *_ in entries)]
        reasons += _unnamed_commits(
            run, work, repo, branches=unnamed, roots=reached, name=name
        )
        for branch in sorted(defaults & set(refs)):
            # commits it made on `main` and left there when it moved to another branch
            if branch in here:
                continue
            commit = work.commit_on(repo, branch, roots=worked, run=run)
            # landed as the head of a pull request too: committed on `main`, then moved to
            # a branch and merged from there
            names = {b for b in refs if work.names_branch(b)} | work.branches_made
            if commit and all(
                run.standing(repo, commit, b) is None
                for b in ("", *sorted(names - defaults))
            ):
                reasons.append(f"commits it made on {branch} of {name} are not landed")
        stash_roots = {os.path.realpath(t) for t in touched} | {
            os.path.realpath(p) for p, _, _, _ in entries
        }
        if work.stashed_in(stash_roots) and _stash_since(repo, since):
            reasons.append(f"a stash it pushed in {name}")
    return list(dict.fromkeys(reasons))
