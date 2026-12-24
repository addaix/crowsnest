# crowsnest.configset

Write one setting into the config file, checked by the real reader (#581, #565).

The writing half of [`crowsnest.configget`](crowsnest.configget.html.md#module-crowsnest.configget). Turning a feature on meant a hand edit of
`config.toml` or a one-off script (a `printf … | cat - config.toml > new && mv`) that a
runbook guard rightly refuses as a redirect into a config file. `crowsnest config set
SECTION.KEY VALUE` and `crowsnest config unset SECTION.KEY` are plain commands instead:

- **Adds, never overwrites, by default.** A key already set to another value is refused
  unless `replace=True`; setting it to the value it has is a no-op, so a runbook step
  can run twice.
- **Checked by the real reader.** The edited file is loaded through the section’s own
  settings function (`config get`’s tables, [`crowsnest.configget.SECTIONS`](crowsnest.configget.html.md#crowsnest.configget.SECTIONS) and
  [`TOP_LEVEL`](crowsnest.configget.html.md#crowsnest.configget.TOP_LEVEL)), with its warnings made errors, before it
  > replaces the old one. An unknown key or a bad value is the reader’s error, and the
  > file is left as it was.
- **Keeps the person’s comments and layout.** One line is inserted, replaced or removed
  under its table header (a top-level key above the first header, where TOML reads it);
  the file is never re-serialised, and its line endings are kept. The edit is then parsed
  and must change exactly that one value, or it is refused (a value spanning lines, an
  odd layout): edit those by hand.
- **Atomic, with a backup.** The new text goes to a temporary file beside the old one,
  `config.toml.bak` keeps the one it replaces (one backup: the next change overwrites
  it), and a rename puts the new one in place. A file changed by someone else while this
  ran is left alone.
- **Only a few keys without a person.** A key is written freely only when it is in
  [`SAFE`](#crowsnest.configset.SAFE): thresholds, schedules and display settings, whose worst effect is a
  > louder or quieter alert here. Every other key (the courier’s sources, keys and
  > delivery, `[trust]`, where data is sent, what runs, the guard’s closing, any key added
  > later) is [`protected()`](#crowsnest.configset.protected) and written only when `confirm` approves the diff; without
  > one it is refused with [`NeedsPerson`](#crowsnest.configset.NeedsPerson). The CLI asks only at an interactive
  > terminal with no Claude Code session in sight ([`person_at_terminal()`](#crowsnest.configset.person_at_terminal)). That is a
  > speed bump, not a boundary: a session can edit the file directly, and can pass the check
  > itself, by detaching (`setsid`: its parent becomes pid 1) or by opening a window in a
  > tmux server and typing the answer with `send-keys`. A gate that holds needs a mark only
  > the person can make (#588). What it makes sure is
  > that the sanctioned verb never widens what one session may do to another, and a
  > runbook guard can tell the two kinds of key apart (`--json`’s `protected`).

VALUE is read as one TOML value (`8`, `true`, `["a", "b"]`, `"quoted"`); text that
is not one is a string (`mac`, `user@host:/srv/x`). Quote a string that would read as
another type: `'"8"'`.

Seams: `readers=` (section name to a `(*, path)` loader that raises on a file it
refuses), `safe=` (the dotted keys written without a person), `confirm=`
(`(diff) -> bool`).

```pycon
>>> parse_value('8'), parse_value('mac'), parse_value('true'), parse_value('["a"]')
(8, 'mac', True, ['a'])
>>> toml_value('a "b"'), toml_value([1, 2.5, True])
('"a \\"b\\""', '[1, 2.5, true]')
```

### Module Attributes

| [`SAFE`](#crowsnest.configset.SAFE)         | their worst effect is an alert, a schedule or a display here.                      |
|---------------------------------------------------------------|------------------------------------------------------------------------------------|
| [`SESSION_VARS`](#crowsnest.configset.SESSION_VARS) | Environment variables a Claude Code session (or another agent) gives its commands. |

### Functions

| [`change`](#crowsnest.configset.change)(dotted[, value, remove, replace, ...])   | Set (or with `remove`, unset) one key; the result says what happened.                                                                                                                                         |
|--------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`no_person`](#crowsnest.configset.no_person)(\*[, environ, stdin, under_claude])   | Why no person may be asked (`""` when one may): stdin must be a terminal, and no agent in sight (none of [`SESSION_VARS`](#crowsnest.configset.SESSION_VARS) set, no `claude` process an ancestor). |
| [`parse_value`](#crowsnest.configset.parse_value)(text)                               | VALUE as TOML when it is exactly one TOML value, else the text itself, a string.                                                                                                                              |
| [`person_at_terminal`](#crowsnest.configset.person_at_terminal)(\*\*kwargs)                  | Whether a person may be asked ([`no_person()`](#crowsnest.configset.no_person) has no reason against it).                                                                                        |
| [`protected`](#crowsnest.configset.protected)(dotted, \*[, safe])                   | Whether `dotted` (`section.key` or a top-level `key`) needs a person's yes.                                                                                                                                   |
| [`toml_value`](#crowsnest.configset.toml_value)(value)                               | One TOML value on one line, for the types a setting takes.                                                                                                                                                    |

### Exceptions

| [`ConfigRefused`](#crowsnest.configset.ConfigRefused)   | The edit was not made; the file is as it was.                          |
|------------------------------------------------------------------|------------------------------------------------------------------------|
| [`NeedsPerson`](#crowsnest.configset.NeedsPerson)     | A protected key, and no person confirmed it (the CLI exits 77 for it). |

### *exception* crowsnest.configset.ConfigRefused

Bases: [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

The edit was not made; the file is as it was.

### *exception* crowsnest.configset.NeedsPerson

Bases: [`ConfigRefused`](#crowsnest.configset.ConfigRefused)

A protected key, and no person confirmed it (the CLI exits 77 for it).

### crowsnest.configset.SAFE *: [frozenset](https://docs.python.org/3/builtins/stdtypes.html#frozenset)[[str](https://docs.python.org/3/builtins/stdtypes.html#str)]* *= frozenset({'attention.evening_hour', 'attention.max_snoozes', 'attention.morning_hour', 'attention.stale_after', 'attention.stuck_after', 'dispatch_overlap.budget', 'dispatch_overlap.fetch', 'guard.alert_every_hours', 'guard.bin_above_gb', 'guard.disk_free_below_gb', 'guard.disk_free_below_percent', 'guard.load_per_core_above', 'guard.pressure_below_percent', 'guard.pressure_every_hours', 'guard.swap_above_gb', 'guard.watch_queues', 'guard.writers_window_hours', 'questions.keep_days', 'relations.entry', 'relations.since', 'relations.title'})*

their worst effect is an alert, a schedule or
a display here. Everything else needs one, including a key added later (#581 review):
the spawn gate (`max_sessions`, `min_available`, `reserve`, `session_mb`), what
decides the close pass (`resources`, `propose_every_hours`), the watch on the
bin’s own job (`bin_stale_hours`), `spawn_model` (every spawn’s spend), `beacon` (whose
history a copy writes into), `recent_days` (how long closed sessions can be found),
and `propose_idle_days` (which sessions the close proposal names). The two budgets
once read unbounded (`dispatch_overlap.budget`, `questions.keep_days`) are back now
that their readers refuse a value past their cap (#587).

* **Type:**
  The keys written without a person’s yes

### crowsnest.configset.SESSION_VARS *= ('CLAUDECODE', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_ENTRYPOINT', 'CLAUDE_PID', 'AI_AGENT')*

Environment variables a Claude Code session (or another agent) gives its commands.

### crowsnest.configset.change(dotted, value=None, `*`, remove=False, replace=False, dry_run=False, path=None, readers=None, safe=frozenset({'attention.evening_hour', 'attention.max_snoozes', 'attention.morning_hour', 'attention.stale_after', 'attention.stuck_after', 'dispatch_overlap.budget', 'dispatch_overlap.fetch', 'guard.alert_every_hours', 'guard.bin_above_gb', 'guard.disk_free_below_gb', 'guard.disk_free_below_percent', 'guard.load_per_core_above', 'guard.pressure_below_percent', 'guard.pressure_every_hours', 'guard.swap_above_gb', 'guard.watch_queues', 'guard.writers_window_hours', 'questions.keep_days', 'relations.entry', 'relations.since', 'relations.title'}), confirm=None)

Set (or with `remove`, unset) one key; the result says what happened.

`{'key', 'file', 'before', 'after', 'changed', 'protected', 'diff', 'backup'}`:
`before` and `after` are the file’s own values (`None` when unset), `backup`
the `.bak` path when one was written. `dotted` may name a settings field whose
file key differs (`guard.min_available_mb`). Raises `KeyError` for a key it does
not write, [`NeedsPerson`](#crowsnest.configset.NeedsPerson) for a protected key nobody confirmed and
[`ConfigRefused`](#crowsnest.configset.ConfigRefused) for any other edit it did not make.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.configset.no_person(`*`, environ=None, stdin=None, under_claude=None)

Why no person may be asked (`""` when one may): stdin must be a terminal, and no
agent in sight (none of [`SESSION_VARS`](#crowsnest.configset.SESSION_VARS) set, no `claude` process an ancestor).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.configset.parse_value(text)

VALUE as TOML when it is exactly one TOML value, else the text itself, a string.

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)

### crowsnest.configset.person_at_terminal(\*\*kwargs)

Whether a person may be asked ([`no_person()`](#crowsnest.configset.no_person) has no reason against it).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.configset.protected(dotted, `*`, safe=frozenset({'attention.evening_hour', 'attention.max_snoozes', 'attention.morning_hour', 'attention.stale_after', 'attention.stuck_after', 'dispatch_overlap.budget', 'dispatch_overlap.fetch', 'guard.alert_every_hours', 'guard.bin_above_gb', 'guard.disk_free_below_gb', 'guard.disk_free_below_percent', 'guard.load_per_core_above', 'guard.pressure_below_percent', 'guard.pressure_every_hours', 'guard.swap_above_gb', 'guard.watch_queues', 'guard.writers_window_hours', 'questions.keep_days', 'relations.entry', 'relations.since', 'relations.title'}))

Whether `dotted` (`section.key` or a top-level `key`) needs a person’s yes.

```pycon
>>> protected('trust.roots'), protected('guard.swap_above_gb'), protected('guard.reap')
(True, False, True)
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.configset.toml_value(value)

One TOML value on one line, for the types a setting takes.

A string goes through JSON’s escaping, which TOML’s basic strings accept
(`ensure_ascii` off, so no surrogate pair is written as two escapes TOML refuses;
DEL, which JSON leaves alone and TOML refuses, escaped by hand).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
