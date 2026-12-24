"""What a session that looks finished may still have to do: shown, never acted on.

``crowsnest close --finished`` lists the sessions whose work is landed. Landed is not
always done. Two more things can be left, and each is named here with its next step:

* **issues**: an issue the session claimed (``crowsnest claim``), or said it closes
  (``Closes #N`` in a ``git commit`` or ``merge``, a ``gh pr create``, ``edit`` or
  ``merge``, or a ``gh api`` write of a pull request), that is still open, not claimed by
  another session now, and with no label handing it on (``[closeout] handoff_labels``);
* **deploy**: a commit on the default branch of an app that its last deploy does not hold,
  made while the session worked or up to a day later, changing a file the session wrote,
  with no open ``needs-deploy`` issue.

**Nothing decides by them.** They are read after the sessions are sorted, no check of the
reaper asks for them, no ``crowsnest close`` line changes with them, and a look that fails
costs its own lines only. Nor is anything fetched: an issue's state comes from
:mod:`crowsnest.refstate`'s store, the default branch is the one the checkout last fetched.

What was looked at and could not be told is listed as ``unknown``, never as done: an issue
whose state or repository is not known, a pull request's text in a file that is gone or was
changed since, an app whose checkout, record or trackers cannot be read.

**Not looked at**, and so not said: a pull request made by a tool other than the shell, a
file written by a shell command rather than an edit tool, a command inside a script, a
repository named by ``GH_REPO``, and a change made in a checkout that is gone, or whose
``origin`` is not on GitHub, when no folder of its path has the name of the app's checkout.

A deploy record is a JSON file, ``{"deployed_at": "...", "sources": {"app/NAME":
{"local_path": "...", "git_sha": "..."}}}``, one per deploy; ``[closeout]
deploy_records`` names the files (``*`` matches). An app no record names is not known to
be one, and says nothing.
"""

from __future__ import annotations

import contextlib
import glob
import itertools
import json
import os
import re
import shlex
import stat
import subprocess
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, MutableMapping
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from crowsnest.links import github_ref

if TYPE_CHECKING:
    from crowsnest.config import CloseoutSettings
    from crowsnest.ownwork import Command, OwnWork
    from crowsnest.registry import LiveSession

__all__ = [
    "cited_issues",
    "configured",
    "deploy_steps",
    "deploys",
    "issue_steps",
    "looker",
]

#: The words, in a label or a title, of an issue that hands a deploy to someone.
NEEDS_DEPLOY = "needs-deploy"

#: How long after a session's last act a commit can still be its work (a queue lands late).
LANDS_WITHIN_S = 24 * 3600.0

#: How long after one run began it may start on another session or ``git`` call: the
#: sessions left then say so.
LOOK_FOR_S = 60.0

_OVER = f"not looked at: the {LOOK_FOR_S:.0f} s for it were over"

#: How much later than its command a file may have changed and still be what was sent.
_SAME_FILE_S = 2.0

#: Bump when what :func:`_acts` keeps changes, so a kept answer is read again.
ACTS_VERSION = 3

#: A record's source is an app's when its name starts with this.
_APP = "app/"

#: GitHub's closing keywords, with the issue they name.
_CLOSES = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+"
    r"(?:https://github\.com/([\w.-]+/[\w.-]+)/issues/|([\w.-]+/[\w.-]+)?#)(\d+)\b",
    re.IGNORECASE,
)

#: A heredoc: its opener, the rest of that line, its body, and the word that ends it.
_HEREDOC = re.compile(
    r"(?<!<)<<(?!<)-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n(.*?)^[ \t]*\2[ \t]*$",
    re.DOTALL | re.MULTILINE,
)

#: A comment line with one apostrophe, which would read as a quote left open.
_APOSTROPHE = re.compile(r"^[ \t]*#[^\n']*'[^\n']*$", re.MULTILINE)

#: Where a heredoc's body was taken out of a command.
_BODY = re.compile("\x01(\\d+)\x01")

#: A variable given a heredoc's text, ``NAME=$(cat <<E``; and one given a command's output.
_GIVEN_BODY = re.compile(r"\s*(?:export\s+)?(\w+)=\"?\$\(\s*cat\s+\x01(\d+)\x01")
_GIVEN_OUTPUT = re.compile(r"\w+=\$\((.*)\)", re.DOTALL)

#: What :func:`_parts` puts round the commands in brackets, whose ``cd`` ends with them.
_OPENS, _ENDS = "\x02(", "\x02)"

#: What may stand before a command in a part of a line: a shell word, or ``NAME=value``.
_BEFORE = re.compile(r"(?:then|do|else|time|exec|!|[({]|\w+=(?!\$\().*)$", re.DOTALL)

#: Commands that only say or look for the words after them.
_ONLY_SAYS = {"echo", "printf", "rg", "grep", "cat", "man", "which"}

#: The ``gh api`` paths that write a pull request, a merge or a commit.
_API_WRITES = re.compile(
    r"/?repos/([^/]+/[^/]+)/(?:pulls(?:/\d+(?:/merge)?)?|merges|git/commits)"
)
_API_FIELD = re.compile(r"-[fFX]|--(?:raw-)?field|--input|--method")

#: The options before a git command that take a value.
_GIT_TAKES = ("-C", "-c", "--git-dir", "--work-tree")

#: The options that name a file holding the text, and ``$(cat FILE)``.
_TEXT_FILE = {"git": ("-F", "--file"), "gh": ("-F", "--body-file", "--input")}
_CAT = re.compile(r"\$\(\s*(?:cat\s+|<\s*)([^\s<>|;&)\x01]+)\s*\)")

#: A repository as ``gh -R`` takes it.
_REPO = re.compile(r"(?:https://)?(?:github\.com/)?([\w.-]+/[\w.-]+?)(?:\.git)?/?")
_PR_URL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/\d+")


def _filled(word: str, names: Mapping[str, str]) -> str:
    """``word`` with each ``$NAME`` the same command gave a value."""
    return re.sub(
        r"\$(?:(\w+)|\{(\w+)\})",
        lambda m: names.get(m.group(1) or m.group(2), m.group()),
        word,
    )


def _parts(text: str) -> Iterator[tuple[list[str], str]]:
    """The simple commands of ``text``, as ``(words, everything it says)``: a message in
    quotes or a heredoc stays with the command it is given to, and a ``$NAME`` the text
    itself sets is filled in. Those in
    brackets stand between ``[_OPENS]`` and ``[_ENDS]``."""
    from crowsnest.ownwork import split_parts

    bodies: list[str] = []
    names: dict[str, str] = {}

    def out(m: re.Match) -> str:
        bodies.append(m.group(4))
        return f"\x01{len(bodies) - 1}\x01{m.group(3)}\n"

    def walk(plain: str) -> Iterator[tuple[list[str], str]]:
        inside = 0
        for part in split_parts(plain):
            if given := _GIVEN_BODY.match(part):
                names[given.group(1)] = bodies[int(given.group(2))]
                continue
            if part.lstrip().startswith("("):
                inside += 1
                yield [_OPENS], ""
            try:
                words = shlex.split(part)
            except ValueError:  # a quote left open
                words = part.split()
            while words and (words[0] == "export" or _BEFORE.match(words[0])):
                name, given, value = words[0].partition("=")
                if given:
                    names[name] = _filled(value, names)
                words = words[1:]
            words = [_filled(w, names) for w in words]
            if words and (run := _GIVEN_OUTPUT.fullmatch(words[0])):
                yield from walk(run.group(1))
            elif words:
                words[0] = re.sub(r"^\w+=\$\(\s*|^\$?\(", "", words[0])
                said = "\n".join(bodies[int(n)] for n in _BODY.findall(part))
                yield words, " ".join(words) + "\n" + said
            if inside and part.rstrip().endswith(")"):
                inside -= 1
                yield [_ENDS], ""

    plain = _HEREDOC.sub(out, text.replace("\\\n", " "))
    yield from walk(_APOSTROPHE.sub("", plain))


def _option(words: list[str], *names: str) -> list[str]:
    """The values given to the options ``names``, as ``-x V``, ``-xV``, ``--long V``
    or ``--long=V``."""
    out = []
    for word, after in itertools.pairwise([*words, ""]):
        name, given, value = word.partition("=")
        if word in names or ("-F" in names and re.fullmatch(r"-[a-z]+F", word)):
            out.append(after)
        elif given and name in names:
            out.append(value)
        elif word[:2] in names and not word.startswith("--"):
            out.append(word[2:])
    return out


def _writer(words: list[str], folder: str) -> tuple[str, str, str] | None:
    """``(tool, repository, folder)`` when a command writes a commit or a pull request."""
    if os.path.basename(words[0]) in _ONLY_SAYS or words[0].startswith("#"):
        return None
    k = next(
        (k for k, w in enumerate(words) if os.path.basename(w) in ("git", "gh")), None
    )
    if k is None:
        return None
    tool, words = os.path.basename(words[k]), words[k + 1 :]
    if tool == "git":
        while words and words[0].startswith("-"):
            if words[0] == "-C" and len(words) > 1:
                folder = _folder(words[1], folder)
            words = words[2 if words[0] in _GIT_TAKES else 1 :]
        return ("git", "", folder) if words[:1] in (["commit"], ["merge"]) else None
    if words[:1] in (["-R"], ["--repo"]):
        words = [*words[2:], *words[:2]]
    if words[:1] == ["api"]:
        paths = [m.group(1) for w in words if (m := _API_WRITES.fullmatch(w))]
        reads = "GET" in {m.upper() for m in _option(words, "-X", "--method")}
        if not paths or reads or not any(_API_FIELD.match(w) for w in words):
            return None
        if paths[0] == "{owner}/{repo}":  # gh fills in the folder's
            return "gh", "", folder
        named = paths
    elif words[:1] == ["pr"] and words[1:2] in (["create"], ["new"], ["edit"], ["merge"]):
        named = _option(words, "-R", "--repo")
    else:
        return None
    if named:
        found = _REPO.fullmatch(named[-1].rstrip(")`"))
        return "gh", found.group(1) if found else "", "" if not found else folder
    urls = [m.group(1) for w in words if (m := _PR_URL.match(w))]
    return "gh", urls[0] if urls else "", folder


def _folder(word: str, here: str) -> str:
    """Where ``cd word`` leads from ``here``, with ``/`` as a shell writes it on every
    system; ``""`` when that cannot be read."""
    word = os.path.expanduser(re.sub(r"^\$(?:HOME|\{HOME\})(?=/|$)", "~", word))
    if word.startswith("-") or re.search(r"[$`]", word):
        return ""
    if not word.startswith(
        "/"
    ):  # else it is itself: joined, it would take a drive's letter
        if not (here or os.path.isabs(word)):
            return ""
        word = os.path.join(here, word)
    return os.path.normpath(word).replace(os.sep, "/")


def _cites(command: Command) -> Iterator[tuple[str, str, str]]:
    """``(repository, number, folder)`` for each issue the command says it closes, the
    repository ``""`` when only the folder tells it; and ``("", "", file)`` for a file of
    text that is gone, or was changed after the command."""
    here, outside = command.cwd, []
    # it may write the file itself, so what counts is a change after it ended
    sent = command.ended or command.until
    for words, said in _parts(command.text):
        if words == [_OPENS]:
            outside.append(here)
        elif words == [_ENDS]:
            here = outside.pop()
        if words[0] in ("cd", "pushd"):
            here = _folder(words[1] if len(words) > 1 else "~", here)
            continue
        found = _writer(words, here)
        if found is None:
            continue
        tool, repo, folder = found
        files = [f for f in _option(words, *_TEXT_FILE[tool]) if f != "-"]
        if tool == "gh":  # `-F` is a file for `gh pr`, and a field for `gh api`
            files = [f.partition("=@")[2] if "=" in f else f for f in files]
        for name in (*filter(None, files), *_CAT.findall(said)):
            file = _folder(name, folder or here)
            try:
                is_ = os.stat(file)
                # a pipe would be waited on for ever
                late = not stat.S_ISREG(is_.st_mode) or is_.st_mtime > sent + _SAME_FILE_S
                said += "" if late else "\n" + Path(file).read_text(encoding="utf-8")
            except (OSError, ValueError):
                late = True
            if late:
                yield "", "", name
        for by_url, by_name, number in _CLOSES.findall(said):
            yield by_url or by_name or repo, number, folder


def cited_issues(
    cites: Iterable[tuple[str, str, str]], *, repo_of: Callable[[str], str]
) -> tuple[list[str], list[str]]:
    """``(urls, unknown)`` for what :func:`_cites` found: a number with no repository is in
    ``repo_of(folder)``, and is unknown when that cannot be told.

    >>> from crowsnest.ownwork import Command
    >>> said = [Command(t, '/w') for t in (
    ...     'gh pr create -R o/r --body "Closes #3, fixes o/s#4"', 'rg "Closes #6"',
    ...     'cd /gone && git commit -m "Resolves #5"', 'git commit -m "Fixes #7"')]
    >>> urls, unknown = cited_issues([c for s in said for c in _cites(s)],
    ...                              repo_of={'/w': 'o/here', '/gone': ''}.get)
    >>> [u.removeprefix('https://github.com/') for u in urls]
    ['o/here/issues/7', 'o/r/issues/3', 'o/s/issues/4']
    >>> unknown
    ['#5, in the repository of /gone']
    """
    found, unknown = set(), set()
    for repo, number, folder in cites:
        if not number:
            unknown.add(f"what the text in {folder} closes")
        elif repo := repo or (repo_of(folder) if folder else ""):
            found.add(f"https://github.com/{repo}/issues/{number}")
        else:
            unknown.add(
                f"#{number}, in the repository of {folder or 'a folder not known'}"
            )
    return sorted(found), sorted(unknown)


def issue_steps(
    urls: Iterable[str],
    *,
    ref_state: Callable[[str], Mapping | None],
    handoff_labels: Iterable[str] = (),
) -> tuple[list[dict], list[str]]:
    """``(steps, unknown)`` for the issues at ``urls``: a step for each one still open with
    no label of ``handoff_labels``, and the ones whose state is not known.

    >>> known = {'https://github.com/o/r/issues/1': {'state': 'open'},
    ...          'https://github.com/o/r/issues/2': {'state': 'closed'},
    ...          'https://github.com/o/r/issues/3': {'state': 'open', 'labels': ['later']}}
    >>> urls = [*known, 'https://github.com/o/r/issues/4']
    >>> steps, unknown = issue_steps(urls, ref_state=known.get, handoff_labels=['later'])
    >>> [s['next'] for s in steps], unknown
    (['close or label https://github.com/o/r/issues/1'], ['https://github.com/o/r/issues/4'])
    """
    handed = {label.casefold() for label in handoff_labels}
    steps, unknown = [], []
    for url in sorted(set(urls)):
        state = ref_state(url)
        if state is None:
            unknown.append(url)
        elif state.get("state") == "open" and not handed & {
            str(label).casefold() for label in state.get("labels") or ()
        }:
            steps.append({"rule": "issues", "next": f"close or label {url}", "url": url})
    return steps, unknown


def deploys(patterns: Iterable[str]) -> tuple[list[dict], list[str]]:
    """``(apps, unread)``: each app's last deploy, ``{"name", "folder", "sha", "at",
    "dirty"}``, out of the deploy records the ``patterns`` match; and the records that
    could not be read, with the patterns that match nothing."""
    from crowsnest.refstate import _when

    last: dict[str, dict] = {}
    unread: list[str] = []
    for pattern in patterns:
        files = glob.glob(os.path.expanduser(pattern))
        unread += [] if files else [pattern]
        for file in files:
            try:
                doc = json.loads(Path(file).read_text(encoding="utf-8"))
                at, sources = _when(doc["deployed_at"]), dict(doc["sources"])
            except (OSError, ValueError, KeyError, TypeError):
                at, sources = None, {}
            if at is None:
                unread.append(file)
            for name, source in sources.items() if at else ():
                if not str(name).startswith(_APP) or not isinstance(source, Mapping):
                    continue
                folder, sha = source.get("local_path"), str(source.get("git_sha"))
                if not isinstance(folder, str) or "\0" in folder or not folder:
                    continue
                if not re.fullmatch(r"[0-9a-f]{7,64}", sha):
                    continue
                if name not in last or last[name]["at"] < at:
                    last[name] = {
                        "name": name[len(_APP) :],
                        "folder": os.path.realpath(os.path.expanduser(folder)),
                        "sha": sha,
                        "at": at,
                        "dirty": bool(source.get("dirty")),
                    }
    return [last[name] for name in sorted(last)], unread


def _undeployed(folder: str, sha: str, *, git: Callable, targets: Callable) -> list[dict]:
    """The commits of the default branch that touch ``folder`` and are not in ``sha``, their
    files as paths from the repository's root."""
    refs = targets(folder)
    if not refs:
        raise RuntimeError("no remote default branch")
    log = git(
        ["-c", "core.quotePath=false", "log", "--name-only", "--format=%x00%H %ct"]
        + [*refs, f"^{sha}", "--", "."],
        cwd=folder,
    )
    out = []
    for entry in log.split("\0")[1:]:
        head, *files = entry.split("\n")
        commit, at = head.split(" ")
        out.append({"commit": commit, "at": float(at), "files": [f for f in files if f]})
    return out


#: Where Claude Code keeps a session's worktree inside a checkout.
_INNER_WORKTREE = re.compile(r"\.claude/worktrees/[^/]+/")


def _root(path: str) -> Path | None:
    """The checkout ``path`` is in, or ``None`` when none is there any more."""
    return next((p for p in Path(path).parents if (p / ".git").exists()), None)


def _wrote(written: str, path: str, *, here: Path | None, repo: str) -> bool | None:
    """Is ``written``, a file the session wrote in the checkout ``here`` of the app's
    repository, that repository's ``path``? ``None``: its checkout is gone (``here`` is
    ``None``), and where in it the file was cannot be told.

    Of a checkout that is gone, only the layout ``worktrees/.../<repo>/<name>/<path>`` can
    be read, ``repo`` being the folder name of the app's own checkout.

    >>> at = '/x/worktrees/app/fix/docs/README.md'
    >>> [_wrote(at, p, here=None, repo='app') for p in ('docs/README.md', 'README.md')]
    [True, None]
    """
    if not written.endswith(f"/{path}"):
        return False
    if here is not None:
        rel = Path(written).relative_to(here).as_posix()
        return _INNER_WORKTREE.sub("", rel, count=1) == path
    before = written[: -len(path) - 1].split("/")
    if "worktrees" not in before:
        return None
    before = before[before.index("worktrees") :]
    return (repo in before and before.index(repo) == len(before) - 2) or None


def deploy_steps(
    written: Iterable[str],
    *,
    between: tuple[float, float],
    apps: Iterable[Mapping],
    undeployed: Callable[[str, str], list[dict]],
    same_repo: Callable[[Path, Path], bool | None],
    handed_off: Callable[[str], tuple[bool, list[str]]],
) -> tuple[list[dict], list[str]]:
    """``(steps, unknown)``: a step for each of ``apps`` whose default branch holds a commit
    made ``between`` the two times, changing a file of ``written``, that its last deploy
    does not; and what could not be told of the apps ``written`` may be in."""
    paths = {w.replace(os.sep, "/"): _root(w) for w in written}
    steps, unknown = [], []
    for app in apps:
        folder = Path(app["folder"])
        root = _root(str(folder / "x")) or folder
        # a checkout is told by its repository; where that is not known, by its folder's name
        near, unsure = {}, False
        for w, here in paths.items():
            same = same_repo(here, root) if here else None
            if same or (here is None and root.name in w.split("/")):
                near[w] = here
            unsure = unsure or (here and same is None and root.name in w.split("/"))
        if unsure:
            unknown.append(f"whether {app['name']} has a change of it to deploy")
        if not near:
            continue
        name = app["name"]
        try:
            commits = [
                c
                for c in undeployed(str(folder), app["sha"])
                if between[0] <= c["at"] <= between[1]
            ]
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            unknown.append(f"whether {name} is deployed: its checkout cannot be read")
            continue
        mine, doubt = [], False
        for commit in commits:
            told = {
                _wrote(w, f, here=here, repo=root.name)
                for f in commit["files"]
                for w, here in near.items()
            }
            if True in told:
                mine.append(commit["commit"])
            doubt = doubt or None in told
        if not mine:
            if doubt and not unsure:
                unknown.append(f"whether {name} has a change of it to deploy")
            continue
        handed, unread = handed_off(str(folder))
        if handed:
            continue
        if app.get("dirty"):  # it was deployed with changes its commit does not name
            unknown.append(
                f"whether {name} is deployed: its last deploy was not a commit"
            )
            continue
        unknown += [
            f"whether an issue in {t} hands on the deploy of {name}" for t in unread
        ]
        steps.append(
            {
                "rule": "deploy",
                "next": f"deploy {name}, or file a {NEEDS_DEPLOY} issue for it",
                "commits": mine,
            }
        )
    return steps, unknown


def _acts(work: OwnWork) -> dict:
    """What a session's transcript says, and nothing a later look could tell better."""
    cites = {c for command in work.commands for c in _cites(command)}
    return {"cites": sorted(map(list, cites)), "written": sorted(work.written)}


def looker(
    settings: CloseoutSettings,
    *,
    ref_state: Callable[[str], Mapping | None] | None = None,
    refs: Mapping[str, Mapping] | None = None,
    claims: Iterable[Mapping] | None = None,
    derived: MutableMapping[str, Any] | None = None,
) -> Callable[[LiveSession], dict]:
    """``(session) -> {"steps": [...], "unknown": [...]}``, for one run over many sessions.

    ``ref_state`` and ``refs`` are :mod:`crowsnest.refstate`'s reader and store, ``claims``
    :func:`crowsnest.ghclaims.local_claims`, ``derived`` where what a transcript says is
    kept while it is unchanged (:func:`crowsnest.guard.derived_store`).
    """
    from crowsnest import ghclaims, guard, ownwork, refstate

    refs = refstate.dflt_store() if refs is None else refs
    if ref_state is None:

        def ref_state(url: str) -> Mapping | None:
            return refstate.state_of(url, store=refs)

    claims = list(ghclaims.local_claims() if claims is None else claims)
    apps, unread_records = deploys(settings.deploy_records)
    memo: dict = {}
    until: list[float] = []  # when this run stops looking, set by its first look

    def once(key: tuple, make: Callable[[], Any]) -> Any:
        if key not in memo:
            try:
                if time.monotonic() > until[0]:
                    raise RuntimeError(_OVER)
                memo[key] = make()
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                memo[key] = exc
        if isinstance(memo[key], Exception):
            raise memo[key]
        return memo[key]

    def repo_of(folder: str) -> str:
        with contextlib.suppress(OSError, RuntimeError, ValueError):
            return once(("repo", folder), lambda: ownwork._slug(Path(folder), guard._git))
        return ""

    def undeployed(folder: str, sha: str) -> list[dict]:
        return once(
            ("log", folder, sha),
            lambda: _undeployed(
                folder, sha, git=guard._git, targets=guard._default_branches
            ),
        )

    def same_repo(one: Path, other: Path) -> bool | None:
        if one == other:
            return True
        names = [repo_of(str(p)).casefold() for p in (one, other)]
        return names[0] == names[1] if all(names) else None

    def handed_off(folder: str) -> tuple[bool, list[str]]:
        """Is there an open ``needs-deploy`` issue; and the trackers that could not say."""
        repo, unread = repo_of(folder), []
        whole = re.compile(rf"(?<![\w.-]){re.escape(repo)}(?![\w-]|\.\w)", re.IGNORECASE)
        for tracker in dict.fromkeys((*filter(None, [repo]), *settings.trackers)):
            doc = refs.get(tracker) or {}
            then = refstate._when(doc.get("fetched_at"))
            now = datetime.now(timezone.utc)
            if then is None or now - then > refstate.DFLT_STALE_AFTER:
                unread.append(tracker)
                continue
            for item in dict(doc.get("items") or {}).values():
                if not isinstance(item, Mapping) or item.get("state") != "open":
                    continue
                title = str(item.get("title") or "")
                marks = [title, *map(str, item.get("labels") or ())]
                if any(NEEDS_DEPLOY in m.casefold() for m in marks) and (
                    tracker == repo or (repo and whole.search(title))
                ):
                    return True, []
        return False, unread

    def acts(session: LiveSession) -> dict:
        files = guard._transcripts(Path(session.transcript))
        stamp = guard._files_stamp(files)
        key = guard._derived_key("closeout", session)
        if derived is not None and stamp is not None:
            with contextlib.suppress(KeyError, TypeError, ValueError, OSError):
                kept = derived[key]
                if kept["files"] == stamp and kept["v"] == ACTS_VERSION:
                    return kept
        found = _acts(ownwork.own_work(files))
        if derived is not None and stamp is not None:
            with contextlib.suppress(Exception):  # a cache never fails its reader
                derived[key] = {**found, "files": stamp, "v": ACTS_VERSION}
        return found

    def look(session: LiveSession) -> dict:
        if not until:
            until.append(time.monotonic() + LOOK_FOR_S)
        if time.monotonic() > until[0]:
            raise RuntimeError(_OVER)
        did = acts(session)
        cited, untold = cited_issues(did["cites"], repo_of=repo_of)
        mine = {
            str(c.get("target") or "")
            for c in claims
            if c.get("session_id") == session.session_id
        }
        others = {
            str(c.get("target") or "")
            for c in claims
            if c.get("live") and c.get("session_id") != session.session_id
        }
        issues, unknown = issue_steps(
            ({u for u in mine if github_ref(u)[0] == "issue"} | set(cited)) - others,
            ref_state=ref_state,
            handoff_labels=settings.handoff_labels,
        )
        waiting: list[dict] = []
        unread = ["whether what it changed is deployed"]
        # what goes wrong with a deploy record costs none of the issues
        with contextlib.suppress(OSError, RuntimeError, ValueError, TypeError):
            began = guard._first_stamp(Path(session.transcript)) or session.started_at
            waiting, unread = deploy_steps(
                did["written"],
                between=(began or 0.0, guard._last_active(session) + LANDS_WITHIN_S),
                apps=apps,
                undeployed=undeployed,
                same_repo=same_repo,
                handed_off=handed_off,
            )
            if did["written"]:
                unread = [*unread, *(f"what is deployed, by {r}" for r in unread_records)]
        return {"steps": [*issues, *waiting], "unknown": [*untold, *unknown, *unread]}

    return look


def configured(
    *, config: str | Path | None = None, derived: MutableMapping[str, Any] | None = None
) -> Callable[[LiveSession], dict] | None:
    """The :func:`looker` of the config file's ``[closeout]`` table, ``None`` when that turns
    it off. It never raises: a table, a record or a store that cannot be read is the
    answer's own failure at each session, since what is only shown must not stop the list."""
    from crowsnest.config import closeout_settings

    try:
        settings = closeout_settings(path=config)
        return looker(settings, derived=derived) if settings.enabled else None
    except Exception as exc:  # noqa: BLE001 -- shown only
        failed = exc

    def look(session: LiveSession) -> dict:
        raise RuntimeError(f"{type(failed).__name__}: {failed}")

    return look
