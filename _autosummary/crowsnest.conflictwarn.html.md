# crowsnest.conflictwarn

Early conflict warning: when a change opens as a PR, say what it will collide with (#305).

Two sessions working in parallel lanes of one repository find out that they edited the
same lines when the second one lands, an hour or a day later, and has to update and
resolve. The collision was knowable the moment the second PR opened: `git merge-tree
--write-tree` against each other open PR, chained through the base, answers it in
milliseconds with no checkout. The oracle that does so is mergeset’s
(`mergeset.collide.pr_collisions()`); this module is the mode around it: *when* to
ask, *whom* to tell, and the switch that turns it on.

When
: A `PostToolUse` hook on `Bash`, filtered by Claude Code’s `if` to
  `gh pr create` (and, with `on_push`, to `git push`), runs
  `crowsnest hook pr-opened` / `crowsnest hook pushed` ([`crowsnest.init.HOOKS`](crowsnest.init.html.md#crowsnest.init.HOOKS)).
  The PR is read from the command’s own output (`gh pr create` prints its url), or,
  for a push, looked up by the pushed branch.

Who is told
: The session that opened or pushed, in the same turn: the hook’s
  `additionalContext`, which Claude Code shows the model next to the tool result. And,
  with `tell_owners`, each live session whose checkout is on the other PR’s branch, by
  [`crowsnest.switchboard.tell()`](crowsnest.switchboard.html.md#crowsnest.switchboard.tell).

What they are told
: A certain textual **conflict** (git’s own list of files) apart from \*\*shares files,
  may interact\*\* (a clean merge of changes to the same files, which only a test can
  clear). The oracle’s words: `mergeset.collide.describe()`.

The switch
: `[conflict_warn] repos` in the config file (`crowsnest.config.conflict_warn_settings()`).
  Empty is off, and a repository not listed is never checked: the mode is rolled out
  to the repositories with parallel lanes first.

A hook runs inside somebody else’s turn, so [`handle()`](#crowsnest.conflictwarn.handle) never raises: every failure is
one line in `hook.log` and a `skipped` reason in the result, and the turn goes on.
`mergeset` is the `integrate` extra; without it the mode is silent.

### Module Attributes

| [`OPENED`](#crowsnest.conflictwarn.OPENED)        | The two hook kinds this module answers (`crowsnest hook <kind>`).                                                   |
|----------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------|
| [`SENDER`](#crowsnest.conflictwarn.SENDER)        | The sender a told session sees.                                                                                     |
| [`CALL_TIMEOUT`](#crowsnest.conflictwarn.CALL_TIMEOUT)  | Seconds any one `git`/`gh` call here may take.                                                                      |
| [`ORACLE_BUDGET`](#crowsnest.conflictwarn.ORACLE_BUDGET) | Seconds the oracle may take in all (`gh`, fetches, merges); what it leaves no time for is reported as not compared. |
| [`MAX_PRS`](#crowsnest.conflictwarn.MAX_PRS)       | At most this many open PRs are compared.                                                                            |
| [`Oracle`](#crowsnest.conflictwarn.Oracle)        | `(repo_spec, number, *, repo) -> report` with mergeset's report shape.                                              |

### Functions

| [`check`](#crowsnest.conflictwarn.check)(repo_spec, number, \*, repo[, ...])          | Run the oracle for `repo_spec#number` in the clone `repo`, and tell the owners.       |
|-----------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------|
| [`clone_for`](#crowsnest.conflictwarn.clone_for)(repo_spec, directories)                  | The first of `directories` that is a checkout of `repo_spec`, or `''`.                |
| [`context_for`](#crowsnest.conflictwarn.context_for)(result)                                | What the opening session is shown: the oracle's lines, and who else was told.         |
| [`directories_named`](#crowsnest.conflictwarn.directories_named)(command, cwd)                    | `cwd`, then every directory the command moves to or points git at, in order.          |
| [`enrolled`](#crowsnest.conflictwarn.enrolled)(repo_spec, patterns)                      | True when `repo_spec` matches one of the `[conflict_warn] repos` patterns.            |
| [`handle`](#crowsnest.conflictwarn.handle)(kind, payload, \*[, config, home, find_pr]) | Answer one `PostToolUse` hook: `{"context": text}`, or `{"skipped": why}`.            |
| [`hook_output`](#crowsnest.conflictwarn.hook_output)(result)                                | The JSON a `PostToolUse` hook prints for `result`, or `None` to print nothing.        |
| [`notify_owners`](#crowsnest.conflictwarn.notify_owners)(repo_spec, report, \*[, ...])        | Tell each live session working on a PR in `report.collisions`; `(told, not_told)`.    |
| [`open_pr_of`](#crowsnest.conflictwarn.open_pr_of)(repo_spec, branch)                      | The number of the open PR whose head is `branch` in `repo_spec`, if any.              |
| [`owners`](#crowsnest.conflictwarn.owners)(repo_spec, branches, sessions, \*[, ...])   | Which live sessions work on each of `branches` (head ref -> key) of `repo_spec`.      |
| [`pr_in_output`](#crowsnest.conflictwarn.pr_in_output)(text)                                 | The `(owner/name, number)` of the last PR url in `text` (what `gh pr create` prints). |

### crowsnest.conflictwarn.CALL_TIMEOUT *= 30*

Seconds any one `git`/`gh` call here may take.

### crowsnest.conflictwarn.MAX_PRS *= 100*

At most this many open PRs are compared.

### crowsnest.conflictwarn.OPENED *= 'pr-opened'*

The two hook kinds this module answers (`crowsnest hook <kind>`).

### crowsnest.conflictwarn.ORACLE_BUDGET *= 60.0*

Seconds the oracle may take in all (`gh`, fetches, merges); what it leaves no time
for is reported as not compared. Under the hooks’ own timeout ([`crowsnest.init.HOOKS`](crowsnest.init.html.md#crowsnest.init.HOOKS)).

### crowsnest.conflictwarn.Oracle

`(repo_spec, number, *, repo) -> report` with mergeset’s report shape.

* **Type:**
  The oracle

alias of [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[…], [`object`](https://docs.python.org/3/builtins/functions.html#object)]

### crowsnest.conflictwarn.SENDER *= 'crowsnest conflict warning'*

The sender a told session sees.

### crowsnest.conflictwarn.check(repo_spec, number, \*, repo, opener_id='', opener='', tell_owners=True, oracle=None, sessions=None, tell=None, owners_of=<function owners>, accepts=<function \_accepts>, head='', told_path=None, events_path=None)

Run the oracle for `repo_spec#number` in the clone `repo`, and tell the owners.

Returns `{"repo", "pr", "text", "report", "told", "not_told"}`: `text` is what the
opening session reads, `told` the sessions working on a collided PR that were told.
`oracle`, `sessions` and `tell` are seams (mergeset’s `pr_collisions`, this
machine’s live sessions, [`crowsnest.switchboard.tell()`](crowsnest.switchboard.html.md#crowsnest.switchboard.tell)); who is told, and when,
is [`notify_owners()`](#crowsnest.conflictwarn.notify_owners). `head` is the asking PR’s commit when the caller knows it better than the forge. Raises
what the oracle raises; [`handle()`](#crowsnest.conflictwarn.handle) is the caller that may not.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.conflictwarn.clone_for(repo_spec, directories)

The first of `directories` that is a checkout of `repo_spec`, or `''`.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.conflictwarn.context_for(result)

What the opening session is shown: the oracle’s lines, and who else was told.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.conflictwarn.directories_named(command, cwd)

`cwd`, then every directory the command moves to or points git at, in order.

```pycon
>>> def posix(paths): return [Path(p).as_posix() for p in paths]
>>> posix(directories_named('cd /w/app && gh pr create --fill', '/home'))
['/home', '/w/app']
>>> posix(directories_named('git -C ../lib push', '/w/app'))
['/w/app', '/w/lib']
>>> posix(directories_named('cd a && cd b && grep -C 3 x', '/w'))
['/w', '/w/a', '/w/a/b']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.conflictwarn.enrolled(repo_spec, patterns)

True when `repo_spec` matches one of the `[conflict_warn] repos` patterns.

```pycon
>>> enrolled('me/app', ['me/*']), enrolled('Me/App', ['me/app']), enrolled('me/app', [])
(True, True, False)
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.conflictwarn.handle(kind, payload, \*, config=None, home=None, find_pr=<function open_pr_of>, \*\*check_kwargs)

Answer one `PostToolUse` hook: `{"context": text}`, or `{"skipped": why}`.

`kind` is [`OPENED`](#crowsnest.conflictwarn.OPENED) or `PUSHED`. Never raises: a failure is a line in
`hook.log` and `{"skipped": ...}`. Off unless the repository is enrolled.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.conflictwarn.hook_output(result)

The JSON a `PostToolUse` hook prints for `result`, or `None` to print nothing.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.conflictwarn.notify_owners(repo_spec, report, \*, opener='', opener_id='', sessions=None, tell=None, owners_of=<function owners>, accepts=<function \_accepts>, told_path=None)

Tell each live session working on a PR in `report.collisions`; `(told, not_told)`.

`report` is mergeset’s `CollisionReport` shape (its
`meta` and each collision’s carry the PR’s `number`, `title`, `head_ref`).
A session is told only when its home accepts messages from other sessions
(`accepts`), and only once per distinct collision (`told_path`). A PR from a
fork, or one whose head is named like the base, is never matched to a session: its
branch name says nothing about this repository’s checkouts.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)], [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]]

### crowsnest.conflictwarn.open_pr_of(repo_spec, branch)

The number of the open PR whose head is `branch` in `repo_spec`, if any.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.conflictwarn.owners(repo_spec, branches, sessions, \*, exclude='', branch_of=<function \_branch_at>, repo_of=<function \_repo_spec_at>)

Which live sessions work on each of `branches` (head ref -> key) of `repo_spec`.

A session owns a branch when its working directory is a checkout of the repository
with that branch checked out (a worktree per lane, or a lane in the main checkout).
`exclude` is a session id left out: the one asking. Each directory is read once.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`object`](https://docs.python.org/3/builtins/functions.html#object), [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`LiveSession`](crowsnest.registry.html.md#crowsnest.registry.LiveSession)]]

### crowsnest.conflictwarn.pr_in_output(text)

The `(owner/name, number)` of the last PR url in `text` (what `gh pr create` prints).

```pycon
>>> pr_in_output('Creating pull request...\nhttps://github.com/o/r/pull/12\n')
('o/r', 12)
>>> pr_in_output('no url here') is None
True
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`int`](https://docs.python.org/3/builtins/functions.html#int)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)
