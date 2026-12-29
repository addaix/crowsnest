# crowsnest.init

Everything a crowsnest session needs before it can be one, set up in one command.

A watching session is not a normal session: it has to hold almost nothing, delegate every
read, and survive being cleared. Those are rules, and rules only bind an agent when they
are re-read from disk on every restart – so they live in a `CLAUDE.md` in the session’s
own directory, shipped as a template here and written out by `crowsnest init`.

Three things get set up, and each is idempotent because a person will run this again:

1. **The rules**: `CLAUDE.md` from [`template_text()`](#crowsnest.init.template_text). A file that is already the
   template is left alone; a file that differs is *never* silently overwritten, because
   the one the user hand-edited is worth more than ours.
2. **The data directory** ([`crowsnest.paths.data_dir()`](crowsnest.paths.html.md#crowsnest.paths.data_dir)): where the ledgers and the
   event log go, per the rule that an app’s own directory holds code and nothing else.
   This is the one place that creates it; everything else only reads the path.
3. **The hooks** ([`HOOKS`](#crowsnest.init.HOOKS)): the two that push events at the watching session –
   registered `async` so that watching costs the watched sessions no wall-clock – and
   the `SessionStart` one that re-prints the roster after every start, clear and
   compaction, which is the only way a roster survives a compaction verbatim. Printed by
   default; merged into `settings.json` on request, after a timestamped backup, adding
   to the existing hook arrays and removing nothing.

```pycon
>>> [h['event'] for h in HOOKS]
['Notification', 'Stop', 'PostToolUse', 'PostToolUse', 'PreToolUse', 'PreToolUse', 'PreToolUse', 'SessionStart', 'SessionStart']
```

### Module Attributes

| [`HOOKS`](#crowsnest.init.HOOKS)        | The hooks a watching session wants, as `settings.json` speaks of them.   |
|---------------------------------------------------------------|--------------------------------------------------------------------------|
| [`OPT_IN_HOOKS`](#crowsnest.init.OPT_IN_HOOKS) | `on` says whether the config file asks for one.                          |

### Functions

| [`chosen_hooks`](#crowsnest.init.chosen_hooks)()                                 | [`HOOKS`](#crowsnest.init.HOOKS), and those of [`OPT_IN_HOOKS`](#crowsnest.init.OPT_IN_HOOKS) the config file asks for.   |
|-------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`init`](#crowsnest.init.init)(\*[, directory, home, store, hooks, ...]) | Set a directory up as a watching session's home.                                                                                                               |
| [`merged_hooks`](#crowsnest.init.merged_hooks)(settings[, hooks])                | A copy of `settings` with every hook present, and the ones that were added.                                                                                    |
| [`repos_beneath`](#crowsnest.init.repos_beneath)(directory, \*[, max_depth])      | How many git repositories lie strictly beneath `directory`, `max_depth` levels down.                                                                           |
| [`settings_snippet`](#crowsnest.init.settings_snippet)([hooks])                      | The `settings.json` fragment these hooks amount to, for a human to paste.                                                                                      |
| [`template_path`](#crowsnest.init.template_path)()                                | The bundled `CLAUDE.md` a watching session is given.                                                                                                           |
| [`template_text`](#crowsnest.init.template_text)()                                | The text of the bundled `CLAUDE.md`.                                                                                                                           |

### crowsnest.init.HOOKS *= ({'async': True, 'command': 'crowsnest hook notification', 'event': 'Notification', 'matcher': '', 'scope': 'user', 'why': 'a session is asking its human for something'}, {'async': True, 'command': 'crowsnest hook stop', 'event': 'Stop', 'matcher': '', 'scope': 'user', 'why': 'a session finished a turn; record its last words'}, {'async': False, 'command': 'crowsnest hook pr-opened', 'event': 'PostToolUse', 'if': 'Bash(\*gh pr create\*)', 'matcher': 'Bash', 'scope': 'user', 'timeout': 120, 'why': 'a PR opened: warn of the open PRs it collides with ([conflict_warn], #305)'}, {'async': False, 'command': 'crowsnest hook pushed', 'event': 'PostToolUse', 'if': 'Bash(\*git\*push\*)', 'matcher': 'Bash', 'scope': 'user', 'timeout': 120, 'why': "a PR's branch was pushed: warn again of its collisions ([conflict_warn], #305)"}, {'async': False, 'command': 'crowsnest hook pre-merge', 'event': 'PreToolUse', 'if': 'Bash(\*gh pr merge\*)', 'matcher': 'Bash', 'scope': 'user', 'timeout': 60, 'why': 'a PR is about to merge: refuse it while a Depends-On change is not in ([depends_on], #309)'}, {'async': False, 'command': 'crowsnest hook pre-merge-api', 'event': 'PreToolUse', 'if': 'Bash(\*gh api\*merge\*)', 'matcher': 'Bash', 'scope': 'user', 'timeout': 60, 'why': 'the same, for a merge through the REST endpoint ([depends_on], #309)'}, {'async': False, 'command': 'crowsnest hook pre-merge-tool', 'event': 'PreToolUse', 'matcher': 'mcp_\_.\*github.\*_\_merge_pull_request', 'scope': 'user', 'timeout': 60, 'why': 'the same, for a merge through the GitHub connector ([depends_on], #309)'}, {'async': False, 'command': 'crowsnest hook compacted', 'event': 'SessionStart', 'matcher': 'compact', 'scope': 'user', 'timeout': 10, 'why': "after a compaction, name the session's standing watches (#373)"}, {'async': False, 'command': 'crowsnest --brief', 'event': 'SessionStart', 'matcher': 'startup|clear|compact', 'scope': 'project', 'why': 're-print the roster after every start, clear and compaction'})*

The hooks a watching session wants, as `settings.json` speaks of them.

The first two are issue #7’s push signal: `Notification` fires exactly when a session
asks its human for something, `Stop` when a turn ends with the transcript in hand.
Both are registered `async`: a measured `crowsnest hook stop` takes about 375 ms
end to end, two thirds of it Python starting up, and a watcher must never be a tax on
the turns it watches. Nothing reads their output, so nothing is lost by not waiting.

The third is the anti-amnesia one – `crowsnest --brief` costs nothing (it reads the
registry, not a single transcript) and its output is re-injected on every start, clear
and compaction, which is what makes the roster part of the content that survives. That
output is the whole point, so this one stays synchronous.

The two `PostToolUse` hooks are the early conflict warning (#305). They are
synchronous because their output is the point (`additionalContext`, read by the
model in the same turn), and filtered by Claude Code’s `if` so Python starts only
for `gh pr create` and `git push`. Neither does anything unless the repository is
listed in `[conflict_warn] repos`.

The three `PreToolUse` hooks land in order across repositories (#309): before a
`gh pr merge`, a `gh api` merge or a merge through the GitHub connector, a PR whose description
declares `Depends-On` is refused while what it names has not landed (and been
released, where that repository makes releases). Synchronous, since a refusal is the
output; the `if` and the matcher start Python only for a merge. Three commands,
because [`merged_hooks()`](#crowsnest.init.merged_hooks) registers a command once per event.

`scope` says which settings file each belongs in. The two push hooks are `user`
hooks: every session on the machine is a session worth watching, so they go in the
config directory’s `settings.json`. The roster hook is a `project` hook: it goes in
the watching session’s own `<directory>/.claude/settings.json`, so that only a
session started there is handed a roster on start. In the user file it would print the
roster into every session on the machine, which is the opposite of what a watcher is for.

### crowsnest.init.OPT_IN_HOOKS *= ({'async': False, 'command': 'in=$(cat); m=; case "$in" in \*\\'<<\\'\*|\*\\'${\\'[\\\\(=~^]\*|\*\\'\*(\\'\*|\*\\'?(\\'\*|\*\\'](\\'\*) m=1;; \*[!a-mo-su-zA-Z0-9_]sed[!a-zA-Z0-9_]\*) case "$in" in \*-i\*|\*-[a-zA-Z]i\*|\*-[a-zA-Z][a-zA-Z]i\*|\*--in-place\*) m=1;; esac;; esac; case "$in" in \*[!a-mo-su-zA-Z0-9_]rm[!a-zA-Z0-9_]\*) case "$in" in \*\\'$\\'\*) m=1;; esac;; esac; [ -z "$m" ] || printf \\'%s\\' "$in" | crowsnest hook plain-command', 'event': 'PreToolUse', 'matcher': 'Bash', 'on': <function <lambda>>, 'scope': 'user', 'timeout': 20, 'why': 'a command that may stop on a prompt nobody answers: refuse it, say why ([plain_commands], #857)'},)*

`on`
says whether the config file asks for one. `plain-command` (#857) reads every Bash
command and refuses one that Claude Code may hold for a person. Its command is a line of
shell that starts Python only for a few of them.

* **Type:**
  The hooks that can refuse what a session does and so are nobody’s by default

### crowsnest.init.chosen_hooks()

[`HOOKS`](#crowsnest.init.HOOKS), and those of [`OPT_IN_HOOKS`](#crowsnest.init.OPT_IN_HOOKS) the config file asks for.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)

### crowsnest.init.init(`*`, directory=None, home=None, store=None, hooks=False, force=False, dry_run=False, now=None)

Set a directory up as a watching session’s home. Idempotent; safe to re-run.

Writes `CLAUDE.md` into `directory` (default: the current one), creates the data
directory (`store`, else [`crowsnest.paths.data_dir()`](crowsnest.paths.html.md#crowsnest.paths.data_dir)), and reports the hooks.
With `hooks=True` it also merges the `user`-scope hooks into `home`’s
`settings.json` (`home` defaults to `$CLAUDE_CONFIG_DIR` or `~/.claude`) and
the `project`-scope ones into `directory/.claude/settings.json`, each after a
backup. See [`HOOKS`](#crowsnest.init.HOOKS) for why the roster hook must not be user-wide. One of
[`OPT_IN_HOOKS`](#crowsnest.init.OPT_IN_HOOKS) is among them only where the config file asks for it.

Returns the plan: one row per thing, each with an `action` – `write` / `create`
/ `add` when it changed, `ok` when it was already right, `conflict` when
something else was there, `skipped` when it was not asked for. `settings` is the
user file’s row and `project_settings` the project file’s.

`repos_beneath` counts the git repositories under `directory`
([`repos_beneath()`](#crowsnest.init.repos_beneath)). Claude Code loads `CLAUDE.md` from every ancestor of a
session’s working directory, so a lookout above them hands its rules – “never do
corpus work” – to every session started in one (#116). A new `CLAUDE.md` is then
not written without `force`; one already there is reported, never moved.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.init.merged_hooks(settings, hooks=({'async': True, 'command': 'crowsnest hook notification', 'event': 'Notification', 'matcher': '', 'scope': 'user', 'why': 'a session is asking its human for something'}, {'async': True, 'command': 'crowsnest hook stop', 'event': 'Stop', 'matcher': '', 'scope': 'user', 'why': 'a session finished a turn; record its last words'}, {'async': False, 'command': 'crowsnest hook pr-opened', 'event': 'PostToolUse', 'if': 'Bash(\*gh pr create\*)', 'matcher': 'Bash', 'scope': 'user', 'timeout': 120, 'why': 'a PR opened: warn of the open PRs it collides with ([conflict_warn], #305)'}, {'async': False, 'command': 'crowsnest hook pushed', 'event': 'PostToolUse', 'if': 'Bash(\*git\*push\*)', 'matcher': 'Bash', 'scope': 'user', 'timeout': 120, 'why': "a PR's branch was pushed: warn again of its collisions ([conflict_warn], #305)"}, {'async': False, 'command': 'crowsnest hook pre-merge', 'event': 'PreToolUse', 'if': 'Bash(\*gh pr merge\*)', 'matcher': 'Bash', 'scope': 'user', 'timeout': 60, 'why': 'a PR is about to merge: refuse it while a Depends-On change is not in ([depends_on], #309)'}, {'async': False, 'command': 'crowsnest hook pre-merge-api', 'event': 'PreToolUse', 'if': 'Bash(\*gh api\*merge\*)', 'matcher': 'Bash', 'scope': 'user', 'timeout': 60, 'why': 'the same, for a merge through the REST endpoint ([depends_on], #309)'}, {'async': False, 'command': 'crowsnest hook pre-merge-tool', 'event': 'PreToolUse', 'matcher': 'mcp_\_.\*github.\*_\_merge_pull_request', 'scope': 'user', 'timeout': 60, 'why': 'the same, for a merge through the GitHub connector ([depends_on], #309)'}, {'async': False, 'command': 'crowsnest hook compacted', 'event': 'SessionStart', 'matcher': 'compact', 'scope': 'user', 'timeout': 10, 'why': "after a compaction, name the session's standing watches (#373)"}, {'async': False, 'command': 'crowsnest --brief', 'event': 'SessionStart', 'matcher': 'startup|clear|compact', 'scope': 'project', 'why': 're-print the roster after every start, clear and compaction'}))

A copy of `settings` with every hook present, and the ones that were added.

Additive by construction: an event’s existing groups are kept, a group with the same
matcher gains one command, and a command already registered anywhere under that event
is not registered twice. Nothing is ever removed – the file belongs to the user, and
the desktop notifier already on their `Stop` hook has to keep working.

```pycon
>>> settings, added = merged_hooks({}, HOOKS[1:2])
>>> settings['hooks']['Stop'][0]['hooks']
[{'type': 'command', 'command': 'crowsnest hook stop', 'async': True}]
>>> [h['command'] for h in added]
['crowsnest hook stop']
>>> merged_hooks(settings, HOOKS[1:2])[1]
[]
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict), [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]]

### crowsnest.init.repos_beneath(directory, `*`, max_depth=3)

How many git repositories lie strictly beneath `directory`, `max_depth` levels down.

The search does not enter a repository it found, nor a hidden directory, nor follow a
symlink: the question is whether `directory` is an *ancestor* of sessions’ working
directories (#116), and one repository answers it as well as its submodules would.
`directory`’s own `.git` does not count.

```pycon
>>> repos_beneath('/no/such/directory')
0
```

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### crowsnest.init.settings_snippet(hooks=({'async': True, 'command': 'crowsnest hook notification', 'event': 'Notification', 'matcher': '', 'scope': 'user', 'why': 'a session is asking its human for something'}, {'async': True, 'command': 'crowsnest hook stop', 'event': 'Stop', 'matcher': '', 'scope': 'user', 'why': 'a session finished a turn; record its last words'}, {'async': False, 'command': 'crowsnest hook pr-opened', 'event': 'PostToolUse', 'if': 'Bash(\*gh pr create\*)', 'matcher': 'Bash', 'scope': 'user', 'timeout': 120, 'why': 'a PR opened: warn of the open PRs it collides with ([conflict_warn], #305)'}, {'async': False, 'command': 'crowsnest hook pushed', 'event': 'PostToolUse', 'if': 'Bash(\*git\*push\*)', 'matcher': 'Bash', 'scope': 'user', 'timeout': 120, 'why': "a PR's branch was pushed: warn again of its collisions ([conflict_warn], #305)"}, {'async': False, 'command': 'crowsnest hook pre-merge', 'event': 'PreToolUse', 'if': 'Bash(\*gh pr merge\*)', 'matcher': 'Bash', 'scope': 'user', 'timeout': 60, 'why': 'a PR is about to merge: refuse it while a Depends-On change is not in ([depends_on], #309)'}, {'async': False, 'command': 'crowsnest hook pre-merge-api', 'event': 'PreToolUse', 'if': 'Bash(\*gh api\*merge\*)', 'matcher': 'Bash', 'scope': 'user', 'timeout': 60, 'why': 'the same, for a merge through the REST endpoint ([depends_on], #309)'}, {'async': False, 'command': 'crowsnest hook pre-merge-tool', 'event': 'PreToolUse', 'matcher': 'mcp_\_.\*github.\*_\_merge_pull_request', 'scope': 'user', 'timeout': 60, 'why': 'the same, for a merge through the GitHub connector ([depends_on], #309)'}, {'async': False, 'command': 'crowsnest hook compacted', 'event': 'SessionStart', 'matcher': 'compact', 'scope': 'user', 'timeout': 10, 'why': "after a compaction, name the session's standing watches (#373)"}, {'async': False, 'command': 'crowsnest --brief', 'event': 'SessionStart', 'matcher': 'startup|clear|compact', 'scope': 'project', 'why': 're-print the roster after every start, clear and compaction'}))

The `settings.json` fragment these hooks amount to, for a human to paste.

```pycon
>>> settings_snippet(HOOKS[-1:])['hooks']['SessionStart']
[{'matcher': 'startup|clear|compact', 'hooks': [{'type': 'command', 'command': 'crowsnest --brief'}]}]
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.init.template_path()

The bundled `CLAUDE.md` a watching session is given.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.init.template_text()

The text of the bundled `CLAUDE.md`.

```pycon
>>> template_text().splitlines()[0]
'# The lookout session'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
