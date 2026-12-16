# crowsnest.overlap

Overlap check at dispatch: before work is handed out, say what in flight it will run into (#306).

The early conflict warning ([`crowsnest.conflictwarn`](crowsnest.conflictwarn.html.md#module-crowsnest.conflictwarn), #305) answers when a change
opens as a PR. By then the work is written. This mode asks the same question one step
earlier, when a session is given the work, and puts one piece of advice on the dispatch
line.

What the work will touch (`touches=`, ordered readers `(prompt, ctx) -> paths`)
: The `--touches` list (globs allowed) always; then [`from_brief()`](#crowsnest.overlap.from_brief): the tracked
  paths the brief names (repo-relative, `$PP/...` or absolute into a checkout of the
  repository, a GitHub `blob` URL, or a file name only one tracked file has), except
  routing documents ([`ROUTING`](#crowsnest.overlap.ROUTING)), which a brief names to be *read*. An open change
  the brief links to by URL is a dependency, whatever its files.

What is in flight (`sources=`, ordered readers `(ctx) -> items`)
: [`from_open_changes()`](#crowsnest.overlap.from_open_changes): the repository’s open changes, through mergeset’s
  `open_changes()` and `declared_overlaps()`
  (the oracle for work not yet written); a live session whose checkout is on a change’s
  branch is listed as its owner. [`from_checkouts()`](#crowsnest.overlap.from_checkouts): what each live checkout of the
  repository changes (its branch against the default branch, and its working tree),
  once per checkout however many sessions share it. [`from_ledgers()`](#crowsnest.overlap.from_ledgers): each live
  session’s `files touched` field ([`crowsnest.ledger.files_touched()`](crowsnest.ledger.html.md#crowsnest.ledger.files_touched)). The
  session that asks is never compared, nor the one being started.

The advice ([`advise()`](#crowsnest.overlap.advise))
: Nothing overlaps: nothing. One open change: `stack on <branch>` (a fork’s change:
  `wait for #N`). One session or checkout: `wait for <it>`. More than one:
  `batch with <a>, <b>`, a set to land together (mergeset decides how).

The switch
: `[dispatch_overlap]` in the config file (`crowsnest.config.DispatchOverlapSettings`):
  on by default, no fetch on `spawn`. It is advice: [`check()`](#crowsnest.overlap.check) never raises, never
  stops a spawn, and gives up at `budget` seconds. A brief that names no file costs
  nothing.

### Module Attributes

| [`STACK`](#crowsnest.overlap.STACK)        | nothing overlaps.                                                                  |
|---------------------------------------------------------------|------------------------------------------------------------------------------------|
| [`WAIT`](#crowsnest.overlap.WAIT)         | nothing overlaps.                                                                  |
| [`BATCH`](#crowsnest.overlap.BATCH)        | nothing overlaps.                                                                  |
| [`SHARES`](#crowsnest.overlap.SHARES)       | Why an item is on the list.                                                        |
| [`BUDGET`](#crowsnest.overlap.BUDGET)       | Seconds the whole check may take before the dispatch line says it ran out of time. |
| [`ROUTING`](#crowsnest.overlap.ROUTING)      | never taken from the brief's prose (`--touches` still declares them).              |
| [`DFLT_TOUCHES`](#crowsnest.overlap.DFLT_TOUCHES) | what the work touches, besides `--touches`.                                        |
| [`DFLT_SOURCES`](#crowsnest.overlap.DFLT_SOURCES) | what is in flight, read in this order.                                             |

### Functions

| [`advise`](#crowsnest.overlap.advise)(items)                                     | The dispatch line's advice for the overlapping `items` (see the module).                                                                                              |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`check`](#crowsnest.overlap.check)(cwd, \*[, files, prompt, name, fetch, ...]) | What the work to be dispatched in `cwd` overlaps; JSON-able, never raises.                                                                                            |
| [`expand`](#crowsnest.overlap.expand)(patterns, tracked)                         | `patterns` with each glob replaced by the tracked files it matches; a plain path is kept as it is (a file the work will create is not tracked yet).                   |
| [`files_named`](#crowsnest.overlap.files_named)(text, tracked, \*[, markers, skip])   | The tracked files `text` names, in the order it names them.                                                                                                           |
| [`from_brief`](#crowsnest.overlap.from_brief)(prompt, ctx)                           | The tracked files the brief names ([`files_named()`](#crowsnest.overlap.files_named)).                                                                   |
| [`from_checkouts`](#crowsnest.overlap.from_checkouts)(ctx, \*[, session_files])          | Each live checkout of the repository that changes the work's files, once however many sessions share it: its branch against the default branch, and its working tree. |
| [`from_ledgers`](#crowsnest.overlap.from_ledgers)(ctx, \*[, ledger_of])                | Each live session whose ledger says it touches the work's files.                                                                                                      |
| [`from_open_changes`](#crowsnest.overlap.from_open_changes)(ctx, \*[, changes_of, ...])     | The open changes that share files with the work, or that the brief links to; each with the live sessions whose checkout is on its branch.                             |
| [`glob_match`](#crowsnest.overlap.glob_match)(path, pattern)                         | Whether `path` matches `pattern`, one segment at a time: `*` and `?` stay inside a segment, `**` crosses them.                                                        |
| [`join`](#crowsnest.overlap.join)(items)                                       | One item per thing in flight: a session item whose sessions all own one change on the list goes into that change; two items with one label become one.                |
| [`ledger_path`](#crowsnest.overlap.ledger_path)(row, repo_spec)                       | One `files touched` row as `(names a repository, path in this one or '')`.                                                                                            |
| [`line`](#crowsnest.overlap.line)(result)                                      | The dispatch line's text for `result`: `''` when there is nothing to say.                                                                                             |
| [`repo_root`](#crowsnest.overlap.repo_root)(directory)                              | The top of the git checkout `directory` is in, or `''`.                                                                                                               |
| [`session_changed_files`](#crowsnest.overlap.session_changed_files)(cwd)                        | What a checkout changes: its branch against the default branch, and every uncommitted path (new files in new folders one by one), relative to its top.                |
| [`shared`](#crowsnest.overlap.shared)(wanted, theirs)                            | The paths of `wanted` that `theirs` touches; `theirs` may hold globs.                                                                                                 |
| [`tracked_files`](#crowsnest.overlap.tracked_files)(root)                               | The files git tracks in the checkout at `root`.                                                                                                                       |
| [`tracked_tail`](#crowsnest.overlap.tracked_tail)(token, tracked, markers)             | The tracked path `token` ends with, when what comes before it names the repository (one of `markers`, its name or its checkout's folder); else `''`.                  |

### Classes

| [`Context`](#crowsnest.overlap.Context)(root, repo_spec, tracked[, wanted, ...])   | What one check knows: the repository, the work's files, and the live sessions.   |
|-----------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------|

### crowsnest.overlap.BATCH *= 'batch with'*

nothing overlaps.

* **Type:**
  The advice’s three forms; the empty string is the fourth

### crowsnest.overlap.BUDGET *= 20.0*

Seconds the whole check may take before the dispatch line says it ran out of time.

### *class* crowsnest.overlap.Context(root, repo_spec, tracked, wanted=(), named=(), fetch=False, sessions=(), checkouts=dict(), notes=list())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What one check knows: the repository, the work’s files, and the live sessions.

#### branch(session)

The branch `session`’s checkout is on, or `""`.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### checkouts *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)*

cwd -> (repo spec, branch), read once per directory.

#### here(session)

Whether `session` works in a checkout of this repository.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

#### *property* markers *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)*

its name and its folder’s name.

* **Type:**
  The words a brief uses for this repository

#### *property* repo_name *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The repository’s name without its owner.

#### sessions *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)* *= ()*

neither the one asking nor the one being started.

* **Type:**
  The live sessions compared

### crowsnest.overlap.DFLT_SOURCES *= (<function from_open_changes>, <function from_checkouts>, <function from_ledgers>)*

what is in flight, read in this order.

* **Type:**
  The default `sources=`

### crowsnest.overlap.DFLT_TOUCHES *= (<function from_brief>,)*

what the work touches, besides `--touches`.

* **Type:**
  The default `touches=`

### crowsnest.overlap.ROUTING *= ('CLAUDE.md', 'AGENTS.md', 'SKILL.md', 'README\*', 'CHANGELOG\*')*

never taken from the brief’s prose
(`--touches` still declares them).

* **Type:**
  File names a brief names to be read, not edited

### crowsnest.overlap.SHARES *= 'shares files'*

Why an item is on the list.

### crowsnest.overlap.STACK *= 'stack on'*

nothing overlaps.

* **Type:**
  The advice’s three forms; the empty string is the fourth

### crowsnest.overlap.WAIT *= 'wait for'*

nothing overlaps.

* **Type:**
  The advice’s three forms; the empty string is the fourth

### crowsnest.overlap.advise(items)

The dispatch line’s advice for the overlapping `items` (see the module).

```pycon
>>> advise([])
''
>>> advise([{'kind': 'change', 'label': 'feat-x'}])
'stack on feat-x'
>>> advise([{'kind': 'change', 'label': '#4', 'fork': True}])
'wait for #4'
>>> advise([{'kind': 'session', 'label': 'parser'}])
'wait for parser'
>>> advise([{'kind': 'change', 'label': 'feat-x'}, {'kind': 'session', 'label': 'parser'}])
'batch with feat-x, parser'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.overlap.check(cwd, \*, files=(), prompt='', name='', fetch=False, budget=20.0, touches=(<function from_brief>, ), sources=(<function from_open_changes>, <function from_checkouts>, <function from_ledgers>), sessions=None, caller=None, repo_of=<function \_repo_spec_at>, branch_of=<function \_branch_at>, root_of=<function repo_root>, tracked_of=<function tracked_files>)

What the work to be dispatched in `cwd` overlaps; JSON-able, never raises.

`files` are declared paths (`--touches`, globs allowed), `prompt` the brief,
`name` the session to be started; `caller` (default: the session running this,
[`crowsnest.lineage.current_session()`](crowsnest.lineage.html.md#crowsnest.lineage.current_session)) is not compared either. `touches` and
`sources` are the ordered readers the module describes. Past `budget` seconds the
check is abandoned (its thread runs on as a daemon) and `skipped` says so.

The result: `advice` ([`advise()`](#crowsnest.overlap.advise)), `items` (each with `kind`, `label`,
`why`, `shared`, `sessions`; a change’s `number`/`url`/`fork`),
`files` (what was compared), `skipped` (why nothing was) and `notes` (what could
not be read).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.overlap.expand(patterns, tracked)

`patterns` with each glob replaced by the tracked files it matches; a plain path
is kept as it is (a file the work will create is not tracked yet).

```pycon
>>> expand(['pkg/*.py', './new.py'], ['pkg/a.py', 'pkg/b.py', 'pkg/x/c.py', 'c.py'])
['pkg/a.py', 'pkg/b.py', 'new.py']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.overlap.files_named(text, tracked, `*`, markers=(), skip=('CLAUDE.md', 'AGENTS.md', 'SKILL.md', 'README\*', 'CHANGELOG\*'))

The tracked files `text` names, in the order it names them.

A token counts when it is a tracked path (repo-relative, `./`-led, with a `:line`
after it, or under a prefix that names the repository: [`tracked_tail()`](#crowsnest.overlap.tracked_tail)), or a
bare file name that exactly one tracked file has. A name two files share says nothing
about which. A file whose name matches `skip` is left out.

```pycon
>>> tracked = ['pkg/lander.py', 'pkg/cadence.py', 'a/util.py', 'b/util.py',
...            'docs/guide.md', 'README.md', '.claude/CLAUDE.md']
>>> files_named('Edit `pkg/lander.py:120`, not cadence.py or util.py; see ./docs/guide.md.', tracked)
['pkg/lander.py', 'pkg/cadence.py', 'docs/guide.md']
>>> files_named('Read .claude/CLAUDE.md and README.md, then $PP/t/r/pkg/lander.py', tracked, markers=['r'])
['pkg/lander.py']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.overlap.from_brief(prompt, ctx)

The tracked files the brief names ([`files_named()`](#crowsnest.overlap.files_named)).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.overlap.from_checkouts(ctx, \*, session_files=<function session_changed_files>)

Each live checkout of the repository that changes the work’s files, once however
many sessions share it: its branch against the default branch, and its working tree.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.overlap.from_ledgers(ctx, \*, ledger_of=<function \_ledger_field>)

Each live session whose ledger says it touches the work’s files. A plain row counts
for a session in a checkout of this repository; `repo:path` from any checkout.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.overlap.from_open_changes(ctx, \*, changes_of=<function \_open_changes>, overlaps_of=<function \_overlaps_of>)

The open changes that share files with the work, or that the brief links to; each
with the live sessions whose checkout is on its branch.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.overlap.glob_match(path, pattern)

Whether `path` matches `pattern`, one segment at a time: `*` and `?` stay
inside a segment, `**` crosses them.

```pycon
>>> glob_match('pkg/a.py', 'pkg/*.py'), glob_match('pkg/deep/a.py', 'pkg/*.py')
(True, False)
>>> glob_match('pkg/deep/a.py', 'pkg/**/*.py'), glob_match('pkg/a.py', 'pkg/**/*.py')
(True, True)
>>> glob_match('a.py', 'a.py'), glob_match('docs/x', '**')
(True, True)
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.overlap.join(items)

One item per thing in flight: a session item whose sessions all own one change on
the list goes into that change; two items with one label become one.

```pycon
>>> join([{'kind': 'change', 'label': 'x', 'sessions': ['a'], 'shared': ['p']},
...       {'kind': 'session', 'label': 'a', 'sessions': ['a'], 'shared': ['q']},
...       {'kind': 'session', 'label': 'b', 'sessions': ['b'], 'shared': ['p']},
...       {'kind': 'session', 'label': 'b', 'sessions': ['b'], 'shared': ['q']}])
[{'kind': 'change', 'label': 'x', 'sessions': ['a'], 'shared': ['p', 'q']}, {'kind': 'session', 'label': 'b', 'sessions': ['b'], 'shared': ['p', 'q']}]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.overlap.ledger_path(row, repo_spec)

One `files touched` row as `(names a repository, path in this one or '')`.

`repo:path` and `owner/name:path` name a repository; a `:line` after the path
and a `./` before it are not part of it.

```pycon
>>> [ledger_path(r, 'acme/widget') for r in
...  ['a.py', 'pkg/a.py:120', './a.py', 'widget:b.py', 'acme/widget:c.py', 'other:d.py']]
[(False, 'a.py'), (False, 'pkg/a.py'), (False, 'a.py'), (True, 'b.py'), (True, 'c.py'), (True, '')]
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`bool`](https://docs.python.org/3/builtins/functions.html#bool), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.overlap.line(result)

The dispatch line’s text for `result`: `''` when there is nothing to say.

```pycon
>>> line({'advice': 'stack on feat-x', 'items': [{'kind': 'change', 'label': 'feat-x',
...     'why': 'shares files', 'shared': ['a.py'], 'number': 3, 'sessions': ['w1']}]})
'overlap: stack on feat-x  (#3 feat-x, worked by w1: a.py)'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.overlap.repo_root(directory)

The top of the git checkout `directory` is in, or `''`.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.overlap.session_changed_files(cwd)

What a checkout changes: its branch against the default branch, and every
uncommitted path (new files in new folders one by one), relative to its top.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.overlap.shared(wanted, theirs)

The paths of `wanted` that `theirs` touches; `theirs` may hold globs.

```pycon
>>> shared(['a/x.py', 'a/b/y.py', 'c.py'], ['a/*.py', 'c.py'])
['a/x.py', 'c.py']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.overlap.tracked_files(root)

The files git tracks in the checkout at `root`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.overlap.tracked_tail(token, tracked, markers)

The tracked path `token` ends with, when what comes before it names the
repository (one of `markers`, its name or its checkout’s folder); else `''`.

This reads `$PP/t/repo/pkg/a.py`, an absolute path into any checkout of the
repository (a worktree’s or the main one), and `github.com/o/repo/blob/main/pkg/a.py`.

```pycon
>>> tracked_tail('$PP/t/widget/pkg/a.py', ['pkg/a.py'], ['widget'])
'pkg/a.py'
>>> tracked_tail('/elsewhere/pkg/a.py', ['pkg/a.py'], ['widget'])
''
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
