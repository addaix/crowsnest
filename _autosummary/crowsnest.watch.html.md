# crowsnest.watch

A stream of what changed, so a monitor is told instead of made to poll.

A session that watches the others has two ways to learn something happened: read the
roster again and compare, or be handed the difference. This module is the second, and it
has two sources.

**The registry diff.** [`snapshot()`](#crowsnest.watch.snapshot) takes the roster, [`diff()`](#crowsnest.watch.diff) compares it with
the one before, and every change worth a line becomes one small dict: a session started
or exited, went from busy to idle (with its last words), or started waiting on its human
(with what for). Nothing here is notified by anyone; it is the same read-only files the
roster reads, at an interval a human would not notice. A busy session appending to its
transcript is *not* an event – it is what busy means – so a working session produces
silence until it stops.

**The hook log.** When the user has wired `crowsnest hook` onto Claude Code’s `Stop`
and `Notification` hooks (see [`crowsnest.hook`](crowsnest.hook.html.md#module-crowsnest.hook)), those two moments are *pushed*
into `<data dir>/events.jsonl` as they happen. [`tail_events()`](#crowsnest.watch.tail_events) reads what has been
appended since the last tick and turns it into `stopped` and `needs-you` events. They
arrive a poll earlier than the registry can notice, and they carry the reason rather than
a guess at it – so when a hook `stopped` and a polled `idle` describe the same turn
ending, the polled one is dropped and the hook’s line is the one that is yielded. With no
hooks installed the file never appears and the stream is exactly the registry diff.

A session that waits on its person often ends each later turn with the same request. Such
an `ask` is told once: [`crowsnest.repeats`](crowsnest.repeats.html.md#module-crowsnest.repeats) says which, and when it is news again
(#810).

**The attention store.** A person can put an item off ([`crowsnest.attention`](crowsnest.attention.html.md#module-crowsnest.attention)’s
`later`) until a time, or until it changes. Nobody schedules that wake – discussion
#51 is explicit that there is no cron for a snooze – so [`attention_wakes()`](#crowsnest.watch.attention_wakes) asks
the same pure [`crowsnest.attention.present()`](crowsnest.attention.html.md#crowsnest.attention.present) the static page and the console
already use, once a tick, for every item still in state `later`. An item that
[`present()`](crowsnest.attention.html.md#crowsnest.attention.present) would no longer show as `later` (because its time
passed, or because it changed while `on_change`) yields one `woke` event, exactly
once: the tick keeps what it has already announced in memory, so a restarted watcher
announcing a wake twice is acceptable, and announcing it never is not.

`crowsnest watch` prints this stream one line per event, which is the shape Claude
Code’s own `Monitor` tool consumes: each line becomes a notification in the watching
session’s conversation.

```pycon
>>> list(events(home='/nonexistent-dir-for-doctest', ticks=1, sleep=lambda s: None,
...             events_path='/nonexistent-dir-for-doctest/events.jsonl'))
[]
```

### Module Attributes

| [`DFLT_INTERVAL`](#crowsnest.watch.DFLT_INTERVAL)       | Seconds between snapshots.                       |
|----------------------------------------------------------------------|--------------------------------------------------|
| [`HOOK_KINDS`](#crowsnest.watch.HOOK_KINDS)          | What a hook event is called in the stream.       |
| [`QUIET_NOTIFICATIONS`](#crowsnest.watch.QUIET_NOTIFICATIONS) | Notification types that are not a request.       |
| [`LOUD_KINDS`](#crowsnest.watch.LOUD_KINDS)          | The kinds that need the person.                  |
| [`KINDS`](#crowsnest.watch.KINDS)               | the registry diff's, the hook log's, and `woke`. |
| [`WORKING`](#crowsnest.watch.WORKING)             | the session is working.                          |

### Functions

| [`attention_wakes`](#crowsnest.watch.attention_wakes)(\*[, store, row_of, home, ...])    | One `woke` event per attention item that just left `later`.                                                                |
|-----------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------|
| [`diff`](#crowsnest.watch.diff)(before, after, \*[, activity])                | The events between two snapshots: started, exited, and every status change.                                                |
| [`events`](#crowsnest.watch.events)(\*[, interval, home, is_alive, sleep, ...]) | Yield one dict per change, forever -- or for `ticks` snapshots when given.                                                 |
| [`hook_event`](#crowsnest.watch.hook_event)(record)                                 | One line of the hook log as an event, or `None` for an event kind we do not stream.                                        |
| [`kinds_of`](#crowsnest.watch.kinds_of)(spec)                                     | The kinds a selection names, or `None` for every kind.                                                                     |
| [`line`](#crowsnest.watch.line)(event, \*[, plain])                           | One event as the line a watcher relays.                                                                                    |
| [`local_time`](#crowsnest.watch.local_time)(stamp, \*[, now])                       | An ISO timestamp as local `HH:MM`, with the date in front when it is not today's, or the raw value when it cannot be read. |
| [`selected`](#crowsnest.watch.selected)(stream, \*[, kinds, mute, skip_ids, ...]) | The events of `stream` whose kind is in `kinds` (`None`: all) and whose session is not muted.                              |
| [`snapshot`](#crowsnest.watch.snapshot)(\*[, home, is_alive, all_homes, config])  | The live sessions right now, keyed by `session_key()`.                                                                     |
| [`tail_events`](#crowsnest.watch.tail_events)(path, position)                        | The JSON lines appended since `position`, and where to resume.                                                             |
| [`tail_position`](#crowsnest.watch.tail_position)(path)                                | Where a reader that wants only *new* lines should start: the end of the file now.                                          |

### crowsnest.watch.DFLT_INTERVAL *= 5.0*

Seconds between snapshots. A turn takes seconds to minutes; five seconds is invisible
to a human and two file listings per tick is nothing.

### crowsnest.watch.HOOK_KINDS *= {'ask': 'ask', 'collision': 'collision', 'intent': 'intent', 'notification': 'needs-you', 'page_fresh': 'fresh', 'page_stale': 'stale', 'stop': 'stopped'}*

What a hook event is called in the stream. `needs-you` and `stopped` are named for
what the human should do about them, which is what the registry statuses are not.

### crowsnest.watch.KINDS *= frozenset({'ask', 'busy', 'collision', 'error', 'exited', 'fresh', 'idle', 'intent', 'needs-you', 'shell', 'stale', 'started', 'stopped', 'waiting', 'woke'})*

the registry diff’s, the hook log’s, and `woke`.

* **Type:**
  Every kind [`events()`](#crowsnest.watch.events) yields

### crowsnest.watch.LOUD_KINDS *= frozenset({'ask', 'error', 'intent', 'needs-you', 'stale', 'waiting', 'woke'})*

The kinds that need the person. In a Markdown line the kind is bolded too, so a scan
catches “waiting” and “error” without reading the line.

### crowsnest.watch.QUIET_NOTIFICATIONS *= frozenset({'idle_prompt'})*

Notification types that are not a request. Claude Code sends `idle_prompt` when a
session has merely sat idle for a minute after finishing a turn – which the `stop`
event already said, with the last words. Streaming it as `needs-you` would wake the
watcher for nothing, several times an hour per session. Observed 2026-09-07.

### crowsnest.watch.WORKING *= ('busy', 'shell')*

the session is working. `shell` is a
session busy with a background task (#561); one whose task wakes it flips between the
two often, and neither flip is news; a move in or out of the pair still is.

* **Type:**
  Statuses that mean the same thing to a watcher

### crowsnest.watch.attention_wakes(`*`, store=None, row_of=None, home=None, all_homes=False, config=None, announced=None, now=None, row_context=None)

One `woke` event per attention item that just left `later`.

Every item still in state `later` is re-read through [`crowsnest.attention.present()`](crowsnest.attention.html.md#crowsnest.attention.present),
the same pure function the static page and the console use, with the item’s *current*
revision – `row_of` is how that row is rebuilt from the document alone, called as
`row_of(doc, home=, all_homes=, config=, row_context=)` so a replacement can build it
the way the verbs did (default `_attention_row()`; a test hands a synthetic row
instead of a live session). An
item [`present()`](crowsnest.attention.html.md#crowsnest.attention.present) no longer shows as `later` – its time
passed, or it changed while `on_change` – has woken; one that a prior call already
announced is not repeated. `announced` is that bookkeeping, kept by the caller
across ticks ([`events()`](#crowsnest.watch.events) keeps its own); a fresh one announces every already-woken
item once, which is the same acceptable-not-silent choice [`events()`](#crowsnest.watch.events) makes for a
restarted watcher.

`row_context` builds the default row and takes every revision
([`crowsnest.rows.RowContext`](crowsnest.rows.html.md#crowsnest.rows.RowContext); by default the config file’s). Like the report’s,
it must be the one the verbs were given: a row built or hashed any other way reads as
changed, and wakes on the first tick (#74, #78).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.watch.diff(before, after, \*, activity=<function <lambda>>)

The events between two snapshots: started, exited, and every status change.

A status change is reported under the *new* status as its kind (`idle`, `busy`,
`waiting`), with the transcript tail read once to say what it means; an idle
session whose last words were an error banner is reported as `error` instead.
`busy` and `shell` count as one state – see [`WORKING`](#crowsnest.watch.WORKING).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.watch.events(\*, interval=5.0, home=None, is_alive=<function pid_alive>, sleep=<built-in function sleep>, ticks=None, events_path=None, all_homes=False, config=None, attention_store=None, row_context=None, resume=None, tick_ends=False, shows=<function <lambda>>)

Yield one dict per change, forever – or for `ticks` snapshots when given.

`all_homes` watches every configured home at once; registry events then carry the
home’s name. Hook events come from this machine’s own hook log and carry none.
`row_context` reaches [`attention_wakes()`](#crowsnest.watch.attention_wakes) ([`crowsnest.rows.RowContext`](crowsnest.rows.html.md#crowsnest.rows.RowContext)),
and must be the one the attention verbs were given. By default it is the config
file’s, read once when the stream starts.

The first snapshot is the baseline and yields nothing, and the hook log is opened at
its end: a monitor that starts up is not told about forty sessions that were already
there, nor about yesterday’s events. `sleep` and `ticks` exist so a test can drive
the loop; nothing else should pass them.

`resume` (a `TickEnd`’s `state`, kept by `write_cursor()`) starts where
an earlier stream stopped instead (#627): its snapshot is the baseline and the hook
log is read from its position, so what changed in between is told, and an item it
already woke for is not woken again. One that does not read as a cursor is a fresh
start, which still says how many repeats its `asked` held back (`held_over()`)
and holds none back for them: what was said since is not read. `tick_ends` yields a
`TickEnd` after each tick’s events.

An ask a session only repeats, told nothing in between, is told once
([`crowsnest.repeats.ToldAsks`](crowsnest.repeats.html.md#crowsnest.repeats.ToldAsks), #810). `shows` says whether the caller shows an
event: an ask its filters drop was not told, so it holds none back. The next tick that
has an event to show, whatever it is, ends with one of kind `HELD_KIND` that
says how many repeats were held back and of which sessions; without any, it comes by
itself once such an ask stood for [`crowsnest.repeats.REPEAT_WINDOW_S`](crowsnest.repeats.html.md#crowsnest.repeats.REPEAT_WINDOW_S).

* **Return type:**
  [`Iterator`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterator)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.watch.hook_event(record)

One line of the hook log as an event, or `None` for an event kind we do not stream.

The keys are the registry events’ keys, so a consumer needs one shape. `status` is
empty because a hook says what *happened*, not what the session is now; a
notification’s kind (`permission_prompt`, `idle_prompt`, …) is what it waits
for, so it goes in `waiting_for`.

A notification whose type is in [`QUIET_NOTIFICATIONS`](#crowsnest.watch.QUIET_NOTIFICATIONS) is not streamed either:
it is Claude Code noticing a session is idle, not the session asking for anything.

```pycon
>>> hook_event({'event': 'stop', 'name': 'lookout', 'detail': 'Merged.'})['kind']
'stopped'
>>> hook_event({'event': 'session-start'}) is None
True
>>> hook_event({'event': 'notification', 'notification_type': 'idle_prompt'}) is None
True
>>> hook_event({'event': 'notification', 'notification_type': 'permission_prompt'})['kind']
'needs-you'
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.watch.kinds_of(spec)

The kinds a selection names, or `None` for every kind.

`spec` is a comma-separated string or a list of kinds ([`KINDS`](#crowsnest.watch.KINDS)) and group
names (`KIND_GROUPS`); empty, `None` or `all` select everything. A name
that is neither raises `ValueError`: a misspelt kind that silently matched nothing
would mute the stream it was meant to tune (#141).

```pycon
>>> sorted(kinds_of('error, stopped'))
['error', 'stopped']
>>> kinds_of('all') is None
True
```

* **Return type:**
  [`frozenset`](https://docs.python.org/3/builtins/stdtypes.html#frozenset)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.watch.line(event, `*`, plain=False)

One event as the line a watcher relays.

By default it is Markdown in the shape every message about a session takes: the
event’s own time in bold, the session’s name in bold, a colon, then one line –
`**14:12** **sweep2-qh**: waiting (crowsnest) — Squash or rebase?`. The time is
the event’s `at`, when it happened, never when it is printed; a name from another
home reads `name@home`; a kind in [`LOUD_KINDS`](#crowsnest.watch.LOUD_KINDS) is bold as well. `plain`
gives the unformatted line the stream always printed
(`14:12  waiting  sweep2-qh (crowsnest) — Squash or rebase?`). `--json` is
neither: it prints the event itself.

```pycon
>>> event = {"at": "2026-09-28T14:12:00+00:00", "kind": "busy", "name": "x",
...          "project": "p", "home": "", "detail": ""}
>>> line(event).endswith("** **x**: busy (p)")
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.watch.local_time(stamp, `*`, now=None)

An ISO timestamp as local `HH:MM`, with the date in front when it is not today’s,
or the raw value when it cannot be read.

```pycon
>>> local_time("not a time")
'not a time'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.watch.selected(stream, `*`, kinds=None, mute=(), skip_ids=(), mute_lookouts=())

The events of `stream` whose kind is in `kinds` (`None`: all) and whose
session is not muted.

`skip_ids` are session ids whose events never pass: the watcher’s own, since a line
about the session that reads the stream wakes it, and answering ends a turn that emits
the next line (#348).

`mute_lookouts` are names muted the way `mute` mutes, except for the kinds that
are addressed *to* a session (`ADDRESSED_KINDS`): an intent or ask for a lookout
names the lookout as its target, and dropping it would drop the very message the
lookout reads the stream for (#397).

A session is muted by its name, or by `name@home` for one home only. This is the
watcher’s filter kept as configuration rather than in a session’s context, where a
compaction loses it and a line-format change breaks a `grep` silently (#141).

```pycon
>>> stream = [{'kind': 'busy', 'name': 'a'}, {'kind': 'waiting', 'name': 'b'}]
>>> [e['name'] for e in selected(stream, kinds=frozenset({'waiting'}))]
['b']
```

* **Return type:**
  [`Iterator`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterator)[[`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### crowsnest.watch.snapshot(\*, home=None, is_alive=<function pid_alive>, all_homes=False, config=None)

The live sessions right now, keyed by `session_key()`.

With `all_homes` every configured home is read (see [`crowsnest.config`](crowsnest.config.html.md#module-crowsnest.config)), each
with its own liveness rule, and every record carries its home’s name.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`LiveSession`](crowsnest.registry.html.md#crowsnest.registry.LiveSession)]

### crowsnest.watch.tail_events(path, position)

The JSON lines appended since `position`, and where to resume.

Three things can have happened to the file since the last read: it was rotated (a new
inode), it was truncated (smaller than the offset), or it did not exist and now does.
A truncated or new file is read from its beginning. A rotated one first finishes the
file that was rotated away – found among the retired files by its inode – from the
remembered offset to its end (#202: a line written between the last read and the
rename must not be lost), then every retired file after it (#399), then reads the
new file from its beginning, so no line is
skipped and none is replayed. When the old file cannot be found (pruned), the new one
is read from its beginning as before. A trailing fragment – a line the writer has not
finished – is left for the next read, except in a retired file, which no one writes.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)], [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`int`](https://docs.python.org/3/builtins/functions.html#int)]]

### crowsnest.watch.tail_position(path)

Where a reader that wants only *new* lines should start: the end of the file now.

```pycon
>>> tail_position('/nonexistent-file-for-doctest')
(-1, 0)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`int`](https://docs.python.org/3/builtins/functions.html#int)]
