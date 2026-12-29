# crowsnest.ownwork

What work a session made itself, and whether that work has landed (#198).

The reaper used to blame a session for every dirty file and unmerged branch in any
repository it had touched: one leftover in a shared checkout kept 7.5 sessions on
average, so idle, finished sessions could not close. This module attributes work to the
session that made it, from the session’s own tool calls (its subagents’ included):

* the files its edit tools wrote (`file_path` / `notebook_path` of any tool but a
  read-only one), and the text of its shell commands, never a tool’s *result* – a
  `git branch -a` listing other sessions’ branches attributes nothing;
* the folders it ran in (each record’s `cwd`).

Then, per checkout it touched ([`own_unlanded()`](#crowsnest.ownwork.own_unlanded)):

* an **uncommitted change** counts when its path is one the session’s edits wrote, one a
  *writing* shell command names (resolved against the folder it ran in: `sed -i`, a
  redirect, `git add`, `mv`…), or one that changed while a writing command that ran in or
  named a folder holding it was running (a script, a formatter, `git stash pop`), a
  command nothing is known of included (`./gen.sh`, `may_write()`) but only to its
  own result; an untracked or added file, moved or unpacked here, counts by its later ctime too; a
  tracked file modified in place that only its edit tools wrote counts only when the
  file’s `git diff HEAD` holds a line they added or removed (#641: a shared file keeps
  other sessions’ lines after this one’s landed);
* a **branch** counts when its name is a word of the session’s commands (or the branch of
  a worktree it entered with `EnterWorktree`);
* a **worktree’s HEAD** counts for a linked worktree the session worked in (started in,
  wrote or committed in, or ran a command there that is not a read); for a
  main checkout (shared, left on its last user’s branch) only when the session named the
  branch or made commits or edits there; on a default branch, the same, so commits on
  `main` it never pushed keep it;
* **commits left on a default branch** checked out nowhere it touched count when no remote
  has them and one was made while a commit-making command of its own ran;
* **commits no command names a holder of** count by the reflogs (`_moves()`, #781): on
  a branch whose name a command computed or `gh pr checkout` chose, and on a detached
  HEAD it has moved off, when made while a commit-making command of its own ran that
  reached the worktree they were made in; a branch that is gone was let go;
* a **gone worktree** counts only when the session worked there and its HEAD is not
  landed (pruning would lose the commits); any other is what `git worktree prune` drops;
* an **operation in progress** (merge, rebase…) counts in any worktree it touched;
* a **stash** counts when the session ran `git stash` in one of the repository’s
  worktrees and an entry made since it began is still in the stash list (a `git stash;
  ...; git stash pop` round trip leaves none, #663).

What it only *looked at* attributes nothing (#663): a read (`git status`, `git log`,
`ls`, a listing such as `git branch -a`) in another session’s worktree does not make
that worktree’s HEAD the session’s, and a branch named only in text the session wrote
into a file (the body of a `cat > report.md <<EOF` not piped on, into text files only,
`_TEXT_FILE`; an `echo ... >> notes` not piped on) is not a branch it made. A
heredoc fed to a shell, piped on, or written to any other file is a script and counts,
and so does an unquoted heredoc’s body or an `echo` that runs `$(...)` or backticks.
`git branch -v` lists only when no name follows it. A line whose one write is a
redirect writes only its target when the rest is a read or text and runs nothing inside
it; any other writer keeps its whole scope. A command’s window for unnamed changes ends
at the next call (or its own result, when that came later: calls made side by side start
together) and, unless it ran in the background or left a job running (a lone
`&` anywhere, `nohup`, …), never runs past `LAST_WINDOW`. The window of one
that went on in the background ends when its notice says it ended (#781), however many
calls came in between. What a text substitutes (`$(...)` in an unquoted heredoc or a
double-quoted body) runs, and is judged as a line of its own. A stash log that
cannot be read keeps (reftable included), and so does a stash pushed after a `cd` or
`-C` whose folder cannot be read.

A branch or HEAD is *landed* when merged into a remote’s default branch, or when its tip is
the head of a merged pull request (a squash merge is never an ancestor of main; GitHub
keeps `refs/pull/N/head`, so deleting such a ref loses nothing). It is *held* when an
open pull request whose head is that very tip, from this repository (not a fork’s
same-named branch), is a draft or states its hold (a body line `Held: <why>`, or a
title opening `HELD`; thorwhalen/my_skills#224): the work has a pointer, which is the
outcome the landing rules accept. A branch rebased here and not pushed again is held by
that pull request too, when its own change (from where it leaves the default branch) is
exactly the pull request’s own change replayed there (`_same_change()`, a tree
compared, never diff text): closing loses nothing. A checkout under an app’s data directory
(`~/.local/share`) holds the app’s runtime state, not a session’s work, and the
uncommitted state of one a package manager keeps (`TOOL_HOMES`: Homebrew, pyenv)
is the tool’s; a commit there is still checked.

A command is read as it was written and in its other spellings
([`crowsnest.spellings`](crowsnest.spellings.html.md#module-crowsnest.spellings)): a variable or a loop’s name put in, `(cd x`, `pushd x`
and `cd x # why` as the `cd` they are, a glob as the files it names. Where it moved to
a folder that no spelling shows (`cd "$(...)"`), a change made in a checkout the session
touched, in the seconds that command ran, is taken for its own. A loop over more values
than are put in keeps the session, unless the whole command surely only looks
(`surely_only_looks()`). A checkout the session
renamed since (`mv`, `git worktree move`) is looked at under its new name.

Every doubt keeps: a git call that fails raises (the reaper keeps the session), and a
pull-request lookup that fails reads as “no pull request”, so nothing is credited.

### Module Attributes

| [`READ_ONLY_TOOLS`](#crowsnest.ownwork.READ_ONLY_TOOLS)   | Tools whose `file_path` is read, never written.       |
|--------------------------------------------------------------------|-------------------------------------------------------|
| [`WRITE_VERB`](#crowsnest.ownwork.WRITE_VERB)        | What a shell command line that may write files holds. |

### Functions

| [`data_roots`](#crowsnest.ownwork.data_roots)()                                       | Where apps keep their data: `$XDG_DATA_HOME`, else `~/.local/share`.                                                                                                                                                                                                                                                                                                                               |
|-----------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`gh_prs`](#crowsnest.ownwork.gh_prs)(slug, branch)                               | The pull requests whose head branch is `branch`, any state, from the `gh` CLI: `[{state, headRefOid, headRepositoryOwner, baseRefName, isDraft, title, body}]`.                                                                                                                                                                                                                                    |
| [`is_held`](#crowsnest.ownwork.is_held)(pr)                                        | Is this open pull request parked on purpose: a draft, or a stated hold?                                                                                                                                                                                                                                                                                                                            |
| [`own_unlanded`](#crowsnest.ownwork.own_unlanded)(work, checkouts, \*, since, git, ...) | Why this session's *own* work in these checkouts is not landed; `[]` when all of it is, or is held.                                                                                                                                                                                                                                                                                                |
| [`own_work`](#crowsnest.ownwork.own_work)(transcripts)                              | The session's own acts, read from its tool *calls* in these transcripts (the main one and its subagents').                                                                                                                                                                                                                                                                                         |
| [`standing`](#crowsnest.ownwork.standing)(repo, rev, branch, \*, is_landed, ...)    | `"landed"`, `"held"`, or `None` (unlanded) for `rev`, the tip of `branch` (`""` for a detached HEAD, which only ancestry can land).                                                                                                                                                                                                                                                                |
| [`wrote_words_at`](#crowsnest.ownwork.wrote_words_at)(transcript, path, words, \*[, ...]) | When the session last *wrote* `words` (`label: value`) as the file's `label` field: the time of its latest `Edit` or `MultiEdit` of the file that succeeded and, applied to the file as its result recorded it (`originalFile`), turned the file's one first-column `label:` line (the field, as the ledger's parser reads it) from something else into `words`, changing that line itself (#611). |

### Classes

| [`OwnWork`](#crowsnest.ownwork.OwnWork)([written, commands, cwds, names, ...])   | A session's own acts: files its edits wrote, its shell commands, where it ran, and the branch names it named without a command (`EnterWorktree`).   |
|---------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------|

### *class* crowsnest.ownwork.OwnWork(written=frozenset({}), commands=(), cwds=frozenset({}), names=(), home='', lines=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A session’s own acts: files its edits wrote, its shell commands, where it ran, and
the branch names it named without a command (`EnterWorktree`).

#### *property* acting_text *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

a
`git show B:file` or `git log main..B` reads a branch, it does not make it
theirs (#583).

Made once per instance (#638): [`names_branch()`](#crowsnest.ownwork.OwnWork.names_branch) asks it once per branch of
every checkout, and rebuilding it each time was 70% of a full roster’s CPU (1,843
rebuilds of 17 sessions’ commands, 1.25M quote-aware splits).

* **Type:**
  [`text`](#crowsnest.ownwork.OwnWork.text) without the read-only parts of its commands (`_READS`)

#### *property* branch_text *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

the
body of a `cat > report <<EOF` heredoc and an `echo ... >> notes` line name
branches it wrote *about*. A heredoc fed to a shell or an interpreter (`bash
<<EOF`, `python - <<EOF`, `ssh host <<EOF`) is a script and still counts.

* **Type:**
  [`acting_text`](#crowsnest.ownwork.OwnWork.acting_text) without the text the session wrote into files (#663)

#### *property* branches_made *: [frozenset](https://docs.python.org/3/builtins/stdtypes.html#frozenset)[[str](https://docs.python.org/3/builtins/stdtypes.html#str)]*

The names its commands gave a new branch (`git switch -c X`, `git push origin
HEAD:X`), which may be gone here since: merged, and deleted.

#### by_tools_only(path, `*`, root)

Its edit tools wrote `path` and no writing shell command could have
([`wrote()`](#crowsnest.ownwork.OwnWork.wrote) without `written`).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### commit_on(repo, branch, `*`, roots, run)

The newest commit of the local `branch` that no remote holds and that was made
while a commit-making command of its own, one that ran in or named a path in one
of `roots`, was running; `""` for none. A shared checkout’s `main` keeps
other sessions’ commits too. One that moved to a folder that cannot be read counts
where it holds that folder’s name, as in [`committing_in()`](#crowsnest.ownwork.OwnWork.committing_in).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### *property* commits_in_gone *: [bool](https://docs.python.org/3/builtins/functions.html#bool)*

Did it make a commit in a folder that is not there any more?

#### committed_in(worktree)

Did a commit-making command run in this worktree, or name it to act on?

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### committing_away()

Its commit-making commands that may have run in a worktree that is gone.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[`Command`]

#### committing_in(root, `*`, beside=(), made_as='')

Its commit-making commands that may have committed in this worktree: one that
ran in it or named a path there (not in a worktree of `beside` that lies inside
it); or that moved to a folder that cannot be read (`cd "$W/fix"`) and holds its
folder’s name, since on a busy machine another session commits in the same
seconds; or that made one in a folder that is gone and had the name this worktree
was made with (`made_as`, git’s own name for it): it was moved since.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[`Command`]

#### home *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

the first `cwd` of its main transcript (#663).

* **Type:**
  Where the session started

#### lines *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[frozenset](https://docs.python.org/3/builtins/stdtypes.html#frozenset), [frozenset](https://docs.python.org/3/builtins/stdtypes.html#frozenset)] | [None](https://docs.python.org/3/builtins/constants.html#None)], ...]* *= ()*

every line those calls added and removed, or
`None` when one of them does not say (#641). See [`owns_dirt()`](#crowsnest.ownwork.OwnWork.owns_dirt).

* **Type:**
  Per path its edit tools wrote

#### named_by_a_write(path, `*`, root)

Did a writing command name `path` itself, or a folder above it that is
inside the checkout at `root` (not `root` itself)?

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### named_to_commit_in(worktree)

Did a commit-making command name a path in this worktree to act on, or move
there from another folder?

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### names_branch(branch)

Whether a command that may act on it (not a read, `_READS`, nor text it
wrote into a file, [`branch_text`](#crowsnest.ownwork.OwnWork.branch_text)), or a name, mentions `branch` as a
whole word.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### other_spellings(path)

Did its edit tools write this very file, or a file in this very folder, under
a path that differs only in letter case (#698) or in how an accent is composed
(#743)? macOS keeps the spelling of a name and ignores it, so
`Foo.py` and `foo.py` are two paths in a transcript and one file on the disk,
and git may report as `Src/` a folder the session wrote as `src/`.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### owns_dirt(path, plus, minus, `*`, landed)

Is any of `path`’s uncommitted change (`plus`/`minus`: the lines `git
diff HEAD` adds and removes) this session’s? It is not only on proof that the
session’s own change landed (#641: a shared file keeps other sessions’ lines
after this one’s landed): every piece its edit tools added is in `landed` (the
file at HEAD, or what gives it made bare, asked for only when needed), none is
among `plus`, and none it removed is among `minus`. Anything else keeps, and
so do lines it wrote that are not known, or wrote under another spelling of the
path ([`other_spellings()`](#crowsnest.ownwork.OwnWork.other_spellings)).

Pieces are compared without whitespace and with curly quotes made straight: a
formatter’s `mine = 1` is the session’s `mine=1`, and the Edit tool writes
a file’s own quote style. A piece counts when a line holds it: an edit’s first
and last lines are often part of a line (“timeout=30” in “run(cmd, timeout=30)”).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### ran_in(worktree)

Did the session run in, edit in, or name this worktree?

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### reached_dirs(is_dir)

The folders its commands ran in, a `cd` followed, and the folder of every
path they name against the folder they ran in. `is_dir` is asked first of the
folder a word would start in: nearly every word is no path, and resolving each
one costs more than all the rest of the check.

* **Return type:**
  [`set`](https://docs.python.org/3/builtins/stdtypes.html#set)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

#### stashed()

Whether the session pushed a stash.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### stashed_in(roots)

Whether the session pushed a stash in one of these worktrees: a `git stash`
that ran in one, `cd`’d into one, or names a path in one.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### *property* text *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

Every command the session ran in the checkout, and the names it used, as one text.

#### worked_in(worktree)

Did the session work in this worktree, not only look at it (#663)? It started
there ([`home`](#crowsnest.ownwork.OwnWork.home)), its edits wrote there, it made commits there, or one of its
commands that is not a read (`_READS`) ran there or names a path there. An
`ls`, `git status` or `git log` in another session’s worktree is a look.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### writes_inside(folders)

Did its edits, or a writing command, name a path at or below one of
`folders`?

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### wrote(path, `*`, root, tools=True, came=False)

Did the session write `path` (absolute, real), in a checkout at `root`?

Yes when its edits wrote it (or a file inside it, for an untracked folder), when a
writing command names it, or when a writing command ran in or named a folder
holding it and the path changed while that command ran (a script, a formatter, a
`git stash pop`). A path that no longer exists counts under such a folder. So
does one that changed while a command ran in a folder nothing can tell
(`Command.unread()`): doubt keeps.
`tools=False` asks only of the shell, and whether it may have changed what the
path *holds*: staging and committing a file its edit tools wrote does not.
`came`: git has the path as untracked or added. A file moved, copied or unpacked
here keeps its old mtime, and its later ctime says when it came; on a file that
was there, a later ctime may be a `chmod`.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.ownwork.READ_ONLY_TOOLS *= frozenset({'Glob', 'Grep', 'LS', 'NotebookRead', 'Read'})*

Tools whose `file_path` is read, never written. Any other tool’s counts as a write,
which errs toward keeping a session.

### crowsnest.ownwork.WRITE_VERB *= re.compile('\\\\bsed\\\\b(?:(?!\\\\bsed\\\\b)[^\\\\n])\*?\\\\s(?:-i|--in-place)|\\\\bperl\\\\b(?:(?!\\\\bperl\\\\b)[^\\\\n])\*?\\\\s-[a-z]\*i|\\\\b(?:truncate|sponge)\\\\s|\\\\bdd\\\\b(?:(?!\\\\bdd\\\\b)[^\\\\n;&|])\*?\\\\sof=|(?<![<>&\\\\d])>{1,2}\\\\s\*[^\\\\s)*

What a shell command line that may write files holds. A read (`cat`, `rg`, `sed
-n`) attributes nothing. Broad on purpose: a write is attributed only to paths the
line names, or that changed while it ran, under a folder the line names or ran in.
Asked through `writes()`, which leaves out the reads a verb’s name slips into.

### crowsnest.ownwork.data_roots()

Where apps keep their data: `$XDG_DATA_HOME`, else `~/.local/share`. Uncommitted
state in a checkout under one is an app’s store (equerry’s verdicts, say), not a
session’s work. An `$XDG_DATA_HOME` that holds the home folder is ignored.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### crowsnest.ownwork.gh_prs(slug, branch)

The pull requests whose head branch is `branch`, any state, from the `gh` CLI:
`[{state, headRefOid, headRepositoryOwner, baseRefName, isDraft, title, body}]`. `[]` when
`gh` cannot answer, which credits nothing.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.ownwork.is_held(pr)

Is this open pull request parked on purpose: a draft, or a stated hold?

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.ownwork.own_unlanded(work, checkouts, \*, since, git, is_landed, prs=<function gh_prs>, memo=None, not_work=None, step=None, tool_homes=None, scan_wait=None)

Why this session’s *own* work in these checkouts is not landed; `[]` when all of
it is, or is held. `checkouts` is `{git common dir: worktree roots it touched}`.
`step(what)` is told each checkout and worktree as it is begun (the reaper names
the one a timeout caught, #558); git answers from `memo` call nothing else.

`git(args, cwd=)` raises when git cannot answer, and so does this (the caller keeps
the session). `memo` carries git and pull-request answers across sessions of one run,
so a shared checkout is asked once. `not_work` are the folders whose checkouts’
uncommitted state is an app’s data (default [`data_roots()`](#crowsnest.ownwork.data_roots)); `tool_homes` those
whose uncommitted state is a package manager’s (default `tool_roots()`), where
only `git status` is skipped. `scan_wait` is how long to wait for a scan another
session of the run asked for (default `SCAN_WAIT_S`).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.ownwork.own_work(transcripts)

The session’s own acts, read from its tool *calls* in these transcripts (the main
one and its subagents’). Raises `OSError` when the first cannot be read.

* **Return type:**
  [`OwnWork`](#crowsnest.ownwork.OwnWork)

### crowsnest.ownwork.standing(repo, rev, branch, `*`, is_landed, prs, git, memo=None, defaults=('main', 'master'))

`"landed"`, `"held"`, or `None` (unlanded) for `rev`, the tip of `branch`
(`""` for a detached HEAD, which only ancestry can land).

Landed: an ancestor of a default branch, or the head of a merged pull request. Held:
the head of an open pull request that is a draft or states its hold – the pull
request must carry this very tip, or local commits past it would hide behind it, and
a hold must come from this repository, not a fork. A merged pull request counts only
into a default branch: one merged into a stacked
branch never reached main (the rule priv#443 uses too). A held pull request whose
head is another commit holds this tip only when the two carry the same change
(`_same_change()`): the branch was rebased here and not pushed again.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.ownwork.wrote_words_at(transcript, path, words, `*`, field_of=None)

When the session last *wrote* `words` (`label: value`) as the file’s
`label` field: the time of its latest `Edit` or `MultiEdit` of the file that
succeeded and, applied to the file as its result recorded it (`originalFile`),
turned the file’s one first-column `label:` line (the field, as the ledger’s parser
reads it) from something else into `words`, changing that line itself (#611). `0.0` when none did (#583).

A ledger’s `state` written by hand has no stamp of its own; this is the one
evidence trusted for when it was written. Nothing else dates it, since a call that
merely carries the words would date an older `done` as new and the reaper would
close the session: a `Write` or a shell redirect may keep the line while adding a
note, a shell line may only read it or write something beside it, and an edit is
judged on the whole file, never on its strings alone (a note’s `state:` looks like
the field in an `old_string`). An edit with no result, or an error, counts for
nothing. A file with more than one first-column `label:` line now, or before the
edit, dates nothing. A state written any other way stays undated and the session is
kept, which is the safe way to be wrong. The latest such edit, since its time is a
lower bound on when the words it holds now were written. Only the main transcript.
Raises `OSError` when a file cannot be read, so the caller keeps the session.

`field_of` reads the field’s value from a file’s text, as its real reader does
(the guard passes `crowsnest.ledger.field_value()`, so `state:done` and
`state: done` are one value); the default reads the one first-column line. Each
call is read from the first `assistant` record that carries it and its result from
the first `user` record: Claude Code also writes copies of both (`api-request-blob`
records) with no time and no recorded file, and a copy must never stand for the call.

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)
