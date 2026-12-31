# crowsnest

One session that watches the others.

A machine running many Claude Code sessions has a question nobody answers: *what are they
all doing, and which of them needs me?* Each session knows only itself, the terminal tabs
are silent until you click them, and the answer lives in forty scrollbacks.

`crowsnest` reads what Claude Code already writes – the registry it keeps for every
running session, and the transcript each session appends to – and answers in three
tiers, cheapest first:

1. **The roster** ([`crowsnest.tools.roster()`](crowsnest.tools.html.md#crowsnest.tools.roster)): who is alive, busy, idle or waiting,
   where, since when. Instant; no transcript is read.
2. **The activity** ([`crowsnest.tools.show()`](crowsnest.tools.html.md#crowsnest.tools.show), [`crowsnest.tools.turns()`](crowsnest.tools.html.md#crowsnest.tools.turns)): what a
   session was last asked, what it last said, the tool it is running now, the question
   it is waiting on – read from the tail of its transcript, which costs the watched
   session nothing and never interrupts it. `turns` pages further back when the tail is
   not enough, and [`crowsnest.tools.brief()`](crowsnest.tools.html.md#crowsnest.tools.brief) looks up openloops’ dated digest of a
   session without reading a transcript at all.
3. **The ask**: a running session can be *messaged* and will answer from its own
   context. That is a Claude Code feature, not a Python one, so it lives in the shipped
   skills (`crowsnest/data/skills/`) rather than here – with the rules that say when it
   is worth a turn of someone else’s context, how a corpus of work is handed to a session,
   and how the watching session stays small enough to be cleared at any moment.
   [`crowsnest.init`](crowsnest.init.html.md#module-crowsnest.init) is what sets a session up to live by them.

And one stream: [`crowsnest.watch.events()`](crowsnest.watch.html.md#crowsnest.watch.events) yields a line every time a session starts,
exits, finishes a turn, or starts waiting on its human, so a monitor is told rather than
made to poll. When the user has wired `crowsnest hook` onto Claude Code’s `Stop` and
`Notification` hooks ([`crowsnest.hook`](crowsnest.hook.html.md#module-crowsnest.hook)), those two moments are pushed into the
stream as they happen instead of being noticed a poll later.

Across all three tiers runs one relation the registry does not record: **who started
whom** ([`crowsnest.lineage`](crowsnest.lineage.html.md#module-crowsnest.lineage)). A fleet of forty reads as a list of forty until the
six that are one dispatcher’s children are drawn as six children;
`crowsnest.spawn.spawn()` therefore writes down its own caller at the moment it
creates a session, when the answer is free and certain, and
[`crowsnest.tools.lineage()`](crowsnest.tools.html.md#crowsnest.tools.lineage) reads the forest back. What older sessions left behind is
recovered once, and marked as the inference it is, by
[`crowsnest.tools.backfill_lineage()`](crowsnest.tools.html.md#crowsnest.tools.backfill_lineage).

Between the roster and the transcript there is a fourth thing, the only one crowsnest
authors: the **ledger** ([`crowsnest.ledger`](crowsnest.ledger.html.md#module-crowsnest.ledger)), one small markdown file per session,
holding what it was last asked and said, what it decided, and what it still needs from a
human. A session writes its own; a watcher reads it and survives being cleared.

Reading the others is the whole point, but the watching session also needs to *create*
the sessions it will then watch: `crowsnest.spawn.spawn()` starts one, named, in a
directory, and waits for the registry to see it.

One record belongs to the person rather than to any session: **attention**
([`crowsnest.attention`](crowsnest.attention.html.md#module-crowsnest.attention)) – which items they have seen, put off until later, marked
done or written a note on, each pinned to a revision of the item so it comes back when
what it asks for changes. `crowsnest seen|later|done|note|undo` write it.

Those are the writes, and they are all of them: a session started, and files that are
crowsnest’s own and live outside any repository – the ledgers, the hook event log, the
spawn records, the attention records (all four under [`crowsnest.paths.data_dir()`](crowsnest.paths.html.md#crowsnest.paths.data_dir)),
and the symlinks the skill installer makes.
crowsnest never writes into another session’s files. It sends a message to a session that
already exists only through [`crowsnest.switchboard`](crowsnest.switchboard.html.md#module-crowsnest.switchboard) (`crowsnest tell`, what the
courier delivers, a lander’s reply, a conflict warning, among others), and ends one in
exactly one place, [`crowsnest.guard`](crowsnest.guard.html.md#module-crowsnest.guard) (#171), with SIGTERM, so the session can be
resumed after. The reaper there ends only a resting session whose ledger says it is done
and whose work is all landed, when a person or the guard’s timer runs it with `apply`;
`crowsnest close <name>` ends one a person named, which stands in for the ledger’s word
but not for the landed work, unless `--verified` says why that is safe. The guard also
sets each session’s `oom_score_adj` on Linux, and refuses a spawn when the machine is
out of room.

```pycon
>>> from crowsnest import live_sessions, roster
>>> live_sessions(home='/nonexistent-dir-for-doctest')
[]
```

### Functions

| [`backfill_lineage`](#crowsnest.backfill_lineage)(\*[, home, all_homes, ...])       | Recover parentage from transcripts, once, and write it into the lineage log.                     |
|-----------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------|
| [`brief`](#crowsnest.brief)(session, \*[, home, all_homes, config, ...]) | openloops' digest for one live session: what it has been doing, dated, in its words.             |
| [`events`](#crowsnest.events)(\*[, interval, home, is_alive, sleep, ...]) | Yield one dict per change, forever -- or for `ticks` snapshots when given.                       |
| [`list_ledgers`](#crowsnest.list_ledgers)(\*[, ledger_dir])                     | Every ledger, most recently written first: name, path, state, and how old it is.                 |
| [`live_sessions`](#crowsnest.live_sessions)(\*[, home, is_alive, is_live, ...])  | Every registered session whose process is running, most urgent first.                            |
| [`read_activity`](#crowsnest.read_activity)(path, \*[, session_id, ...])         | Read the tail of a transcript into an [`Activity`](#crowsnest.Activity). |
| [`read_ledger`](#crowsnest.read_ledger)(name, \*[, ledger_dir])                | One session's ledger as a JSON-able dict; a shaped empty one when there is none.                 |
| [`read_turns`](#crowsnest.read_turns)(path, \*[, last, before])               | The last `last` turns of a transcript, oldest first; `before=N` pages back.                      |
| [`resolve`](#crowsnest.resolve)(session, \*[, home, all_homes, ...])       | The live session a human means by `session`.                                                     |
| [`roster`](#crowsnest.roster)(\*[, home, all_homes, config, ...])         | Every live session, most urgent first, each with a clipped view of its activity.                 |
| [`show`](#crowsnest.show)(session, \*[, home, all_homes, config, ...])  | One session in full: its registry record, its activity unclipped, and its links.                 |
| [`spawn`](#crowsnest.spawn)(name, \*, cwd[, prompt, model, effort, ...]) | Start a session named `name` in `cwd`, and wait for the registry to see it.                      |
| [`turns`](#crowsnest.turns)(session, \*[, last, before, home, ...])      | The last `last` turns of a session, oldest first; `before=N` pages back from turn N.             |
| [`update_ledger`](#crowsnest.update_ledger)(name, \*[, ledger_dir, restamp])     | Rewrite the named fields of one ledger and leave every other byte of it alone.                   |

### Classes

| [`Activity`](#crowsnest.Activity)([session_id, last_event_at, ...])        | What one session is doing, as its transcript tail reads.                  |
|----------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------|
| [`LiveSession`](#crowsnest.LiveSession)(pid, session_id, name, cwd, ...)      | One running session, as the registry describes it.                        |
| [`Turn`](#crowsnest.Turn)(index, prompt, prompt_at, reply, ...[, ...]) | One exchange: a human prompt, what the assistant did, and its last words. |

### *class* crowsnest.Activity(session_id='', last_event_at='', last_user_prompt='', last_prompt_at='', last_assistant_text='', last_text_at='', recent_tools=(), in_flight=(), pending_question='', turn_open=False, errored=False, git_branch='', tail_complete=True, tail_turns=0, locators=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What one session is doing, as its transcript tail reads. Flat and JSON-shaped.

`in_flight` lists tool calls with no result yet, oldest first: normally one, several
when calls were issued in parallel. `pending_question` is the first question of an
in-flight `QUESTION_TOOL` call – a session waiting on a person.
`tail_complete` says whether the window reached the start of the file, which is what
makes the difference between “no prompt in the tail” and “no prompt at all”.
`tail_turns` is how many human prompts the window held: the session’s turn count
when `tail_complete` is true, and a floor otherwise. `locators` are the typed
references openloops found in the window – issues, pull requests – each a dict with
`type`, `url` and `text`, oldest first.

#### as_dict()

The activity as a plain dict.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### *class* crowsnest.LiveSession(pid, session_id, name, cwd, kind, status, waiting_for, status_since, started_at, remote_control, version, transcript, home='', bridge_session_id='', socket='', proc_start='', pid_domain='', name_source='')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One running session, as the registry describes it. Flat and JSON-shaped.

#### as_dict()

The record as a plain dict, with its `project` and `label` added.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

#### *property* label *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The name the user gave the session, else the head of its id.

#### name_source *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

`user`, or `derived` from the folder.
Any other, and `''` (an older Claude Code), may be a title made from the
conversation.

* **Type:**
  Where the name comes from (`nameSource`)

#### pid_domain *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

`darwin`, or on Linux
`linux:<boot id>:pid:[<namespace>]`), so a transport can tell this host’s
sessions from a synced copy of another’s.

* **Type:**
  Where that pid means anything (`pidDomain`

#### proc_start *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

a UTC date
like `ps -o lstart` prints on macOS, clock ticks since boot on Linux), so a
reused pid can be told from the session that registered it.

* **Type:**
  When the process started, as Claude Code recorded it (`procStart`

#### *property* project *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The working directory’s last component – the name a human uses for it.

#### *property* public_label *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

the name only when a person gave it
or it comes from the folder, else the project and the head of the id. Claude Code
titles an unnamed session from what was asked in it; a title the person asked for
with a bare `/rename` is recorded as theirs and cannot be told apart.

```pycon
>>> s = LiveSession(1, 'abcdef0123', 'Rotate the bank key', '/w/demo', '', '', '',
...                 0, 0, False, '', '')
>>> s.public_label
'demo abcdef01'
```

* **Type:**
  The label for words that leave the machine

#### *property* session_url *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The session on claude.ai, when it runs with Remote Control; else `''`.

#### socket *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

The session’s inbox socket (`messagingSocketPath`), where a message to it is
posted ([`crowsnest.switchboard`](crowsnest.switchboard.html.md#module-crowsnest.switchboard)); `''` when it has none (bare mode, an older
Claude Code) or the record comes from another machine, whose socket is not here.

### *class* crowsnest.Turn(index, prompt, prompt_at, reply, reply_at, tools, texts=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One exchange: a human prompt, what the assistant did, and its last words.

`texts` is everything it wrote in the turn, oldest first, `reply` (its last words)
included: a long turn often answers first and then works on, so an answer may stand
in any of them.

#### as_dict()

The turn as a plain dict.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.backfill_lineage(`*`, home=None, all_homes=False, config=None, lineage_path=None, events_path=None, ledger_dir=None, write=True)

Recover parentage from transcripts, once, and write it into the lineage log.

Every `crowsnest spawn <name>` a session ever *ran* is still in that session’s
transcript, which is enough to give a machine that has been running for weeks a graph
on the first report instead of an empty one. It is inference – the command may have
failed – so every edge is written marked `inferred` and is drawn as a guess, never
as a record.

Three guards keep it honest. The command must be the head of a shell segment, so a
`grep` for the phrase or a commit message about it is not a spawn. A name is only
taken when something else on the machine also knows it – a live session, a ledger, or
a name either log has used. And a child that already has a *recorded* edge is left
alone: the backfill may fill gaps, never overwrite what was witnessed.

`write=False` writes nothing, and the `graph` it returns then includes the edges it
would have added – a dry run whose picture did not show them would be answering a
different question from the one that was asked. Returns
`{"found", "added", "skipped", "edges", "graph"}`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.brief(session, `*`, home=None, all_homes=False, config=None, digests_store=None)

openloops’ digest for one live session: what it has been doing, dated, in its words.

A digest is written by openloops when a session’s turn ends, so this answers “what has
this session been up to” without reading a transcript at all, and without spending a
turn of that session’s context. It is a lookup, not a second reader: the digest’s
content is openloops’ business, and `digests_store` is the seam it reads from.

`digest` is `None` when openloops has not digested this session yet – a normal
state for a session started minutes ago – and `why` says so.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.events(\*, interval=5.0, home=None, is_alive=<function pid_alive>, sleep=<built-in function sleep>, ticks=None, events_path=None, all_homes=False, config=None, attention_store=None, row_context=None, resume=None, tick_ends=False, shows=<function <lambda>>)

Yield one dict per change, forever – or for `ticks` snapshots when given.

`all_homes` watches every configured home at once; registry events then carry the
home’s name. Hook events come from this machine’s own hook log and carry none.
`row_context` reaches `attention_wakes()` ([`crowsnest.rows.RowContext`](crowsnest.rows.html.md#crowsnest.rows.RowContext)),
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

### crowsnest.list_ledgers(`*`, ledger_dir=None)

Every ledger, most recently written first: name, path, state, and how old it is.

The cheap sweep. A watcher runs this to see which sessions have said anything lately
and reads only the ledgers that matter.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.live_sessions(\*, home=None, is_alive=<function pid_alive>, is_live=None, home_name='')

Every registered session whose process is running, most urgent first.

Ordered by `STATUSES` and then by how recently the status changed, so a roster
printed from this list reads top-down as: waiting on you, then working, then idle,
newest first within each.

`home` is the Claude Code config directory to read – a synced copy of another
machine’s works the same way, which is how one roster can cover several hosts.
`is_alive` decides whether a registry file still has a process behind it; for a
synced copy pass `is_live=fresh_within(...)` instead, which replaces the pid check
with a freshness rule. `home_name` is stamped on every record so a roster over
several homes can say where each row came from.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`LiveSession`](crowsnest.registry.html.md#crowsnest.registry.LiveSession)]

### crowsnest.read_activity(path, `*`, session_id='', tail_bytes=262144, recent=6, cache=None)

Read the tail of a transcript into an [`Activity`](#crowsnest.Activity).

Costs the watched session nothing: the file is opened read-only and the session is
never signalled, messaged or otherwise made aware.

`cache` (a mapping of key to `{"stamp", "activity"}`, `dflt_cache()`) answers
from an earlier reading while the file is unchanged, and keeps each new one; `None`
(the default) reads every time.

* **Return type:**
  [`Activity`](crowsnest.activity.html.md#crowsnest.activity.Activity)

### crowsnest.read_ledger(name, `*`, ledger_dir=None)

One session’s ledger as a JSON-able dict; a shaped empty one when there is none.

`fields` always carries all of `FIELDS`, missing ones as `''`, so a caller
never has to test for a key. `free` is the part below the first heading, and
`text` is the file exactly as it is on disk.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.read_turns(path, `*`, last=5, before=None)

The last `last` turns of a transcript, oldest first; `before=N` pages back.

Reads the whole file. This is the deep path, taken on request when the tail did not
carry enough context – still cheaper than a turn of the watched session’s own.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Turn`](crowsnest.activity.html.md#crowsnest.activity.Turn)]

### crowsnest.resolve(session, `*`, home=None, all_homes=False, config=None, exact=False)

The live session a human means by `session`.

`exact` takes only a whole label (the name, or an unnamed session’s id head) or a
whole id, for a caller with nobody to catch a wrong pick: an intent delivered by the
courier names a row of a page published a minute ago, whose session may have exited
while another, whose name it begins, lives on.

Tried in order: the exact session id, the exact registry name, a unique name prefix, a
unique session-id prefix, the pid. `name@home` names a session in one home when
several homes are read. Raises `KeyError` naming the candidates when nothing or too
much matches – an ambiguous pick is a wrong pick half the time.

The exact id comes first because it is what a printed `crowsnest open` names
([`crowsnest.lineage.open_command()`](crowsnest.lineage.html.md#crowsnest.lineage.open_command)), and a whole id must not lose to its own
prefix: an id that happens to begin another session’s id would otherwise be ambiguous.

* **Return type:**
  [`LiveSession`](crowsnest.registry.html.md#crowsnest.registry.LiveSession)

### crowsnest.roster(`*`, home=None, all_homes=False, config=None, activity=True, links=None, ledger_dir=None, resolvers=None, text_limit=240, archive=False, claims_store=None, background=None, memory=False, watches=False, scheduler=None, \_pages=None)

Every live session, most urgent first, each with a clipped view of its activity.

`background` (a callable returning [`crowsnest.agents.blocked_background()`](crowsnest.agents.html.md#crowsnest.agents.blocked_background)’s
list, or `None`) adds `background_blocked`: the background sessions that wait on
the person and hold no process, which the registry cannot list (#187). Off by default
(`None`): the command costs a subprocess, and reads only this machine’s own account.

`activity=False` skips the transcript tails and answers from the registry alone –
instant, and enough to know who is waiting. `all_homes` reads every configured
home (see [`crowsnest.config`](crowsnest.config.html.md#module-crowsnest.config)) and stamps each row with its home’s name.

`links` resolves the references each session wrote – in its last words, in the
question it is waiting on, and in its ledger – into URLs, so the page can render
every one of them as a link rather than as text a reader has to reconstruct
([`crowsnest.links`](crowsnest.links.html.md#module-crowsnest.links); `resolvers` is that module’s seam, and `ledger_dir` says
where the ledgers are).

\*\*It follows `activity` unless it is asked for.\*\* Resolving costs a ledger read per
session, which is nothing next to a transcript tail and everything next to a registry
listing – and `activity=False` promises “instant”. Pass `links=True` to have both.

`ledger_dir=None` is the config file’s `[report] ledger_dir`
([`crowsnest.config.report_settings()`](crowsnest.config.html.md#crowsnest.config.report_settings)), the ledgers the report reads, else
`<data dir>/ledger`.

Every row carries `model` and `model_source`: the model the session was started
on and where that was read (`'flag'`, `'settings'` for the account’s default it
inherited, `''` when unknown or on another machine; `crowsnest.spawn.session_model()`).

Every row carries `add_dirs`: the folders the session was started with beside its
`cwd` (`crowsnest.lineage.added_folders()`), `[]` for none, and `None` when
nobody recorded it, as for a session `crowsnest spawn` did not start. What was added
later, in the session or by a resume by hand, is not seen. A home that is a copy of
another machine’s says it only when the copy brings that machine’s record along
(`crowsnest.lineage.brought_path()`).

Every row carries `said_at` and `said_at_basis`, which say when the thing the row
quotes was said, taken from its source ([`crowsnest.said`](crowsnest.said.html.md#module-crowsnest.said)). That thing is the last
words, the question the session waits on, or the call in flight. Both are empty when
no source gives a time. Every surface renders the time from these two fields.

`archive=True` (#303) gives each session that said it can be archived
(`archivable()`) an `archive` field, `{"archivable": bool, "why": str}`:
archivable only when the closing checks agree ([`crowsnest.guard.archive_state()`](crowsnest.guard.html.md#crowsnest.guard.archive_state)),
so one with unlanded work of its own is not, whatever it said. Off by default, since
it runs git for those sessions; a session on another machine is never judged (its
checkouts are not here), and a failure leaves the rows unmarked and says why in
`archive_error`.

`memory=True` (#516, off by default: it costs one `ps` call) gives each session of
this machine an `rss_mb`, the resident size of its process tree
([`crowsnest.memory`](crowsnest.memory.html.md#module-crowsnest.memory)); a session on another machine gets none.

`watches=True` (#373, off by default: it reads whenthen) gives a session whose
standing watch is overdue a `watch_overdue` field, the names of those watches
([`crowsnest.standing.overdue_by_session()`](crowsnest.standing.html.md#crowsnest.standing.overdue_by_session); `scheduler` is its seam).

A session holding a live claim on GitHub (`claim()`, ADR 0002) gets a `claims`
field, the URLs it holds, from this machine’s record (`claims_store`); nothing is
fetched, and a row with none has no such field.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.show(session, `*`, home=None, all_homes=False, config=None, recent=6, links=True, ledger_dir=None, resolvers=None)

One session in full: its registry record, its activity unclipped, and its links.

`links` resolves every reference the session wrote – in its ledger and in its own
words – into a URL, a bare `#17` included ([`crowsnest.links`](crowsnest.links.html.md#module-crowsnest.links)). Unlike the
roster’s, this list is not cut short: a person asking about one session wants all of
them.

`session` carries `session_url` (claude.ai, when the session runs with Remote
Control) and `open_command` (the terminal command that reaches it either way), as
every [`roster()`](#crowsnest.roster) row does – the two things a page naming the session links it by.
`memory` is there only for a session on this machine that runs under a memory limit
([`crowsnest.memlimit.usage()`](crowsnest.memlimit.html.md#crowsnest.memlimit.usage)).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.spawn(name, `*`, cwd, prompt='', model=None, effort='', remote_control=True, spawner=None, home=None, profile='', config=None, wait=20.0, add_dirs=(), binary='', lineage_path=None, trust=False, peek=None, permission_mode=None, press=None, close=None, resume='', gate=None, reports_to='', auto_trust=None, for_app='', owner_asked='', memory_max=None)

Start a session named `name` in `cwd`, and wait for the registry to see it.

`add_dirs` are further directories the session is allowed to work in (a fleet
manager gets every repository of its fleet this way).

`spawner` is the seam: a callable `(argv, *, cwd, name, home)` that starts the
built `claude` command line somewhere a person can find it – `argv[0]` is the
bare name unless the caller chose one, so a spawner resolves it for its own target
(`local_argv()` does that for this machine) – under the account
`home` (`None`: the spawner’s own) – the default is `default_spawner()`’s
pick, and `child_env()` and `env_prefix()` are what a spawner derives its
environment with. `xa spawn` is the pointed replacement, adding hosts and a phone
web UI; it gets the account as one path to translate, not a local environment.

`home` is both the home whose registry is watched for the new session and the
account it is started under; left out, both are the spawning session’s own, so a
crowsnest session on one account creates sessions on that account. `profile` names
a home instead of spelling it ([`crowsnest.account.account_home()`](crowsnest.account.html.md#crowsnest.account.account_home), which also
reads `$CROWSNEST_PROFILE`); giving both is an error. `binary` is the `claude`
to run; left out, each local spawner runs the one this session runs.

`reports_to` names the session the new one reports to, when that is not the one
spawning it; the `spawn` line keeps it, with where the session was started to work
(`cwd`, `add_dirs`, the permission mode), for `crowsnest relations` (#219).

Returns `{"name", "pid", "session_id", "session_url", "how", "home", "parent", "model"}`, `model`
being the one it was started on (`pick_model()`: `''` is the account’s own) and `home` the
account the session was started under (`""`: the spawning session’s own). When the
registry file never shows up within `wait` seconds, `pid` is `0` and `how`
says so – the session may still be starting, or may have failed before it could
register.

`parent` is the session that asked for this one, and the reason it is here is that
**this is the only moment anyone knows it for free**. Everything downstream – the
spawn graph on the report, `crowsnest lineage`, “whose children are these six” –
is recovery work if it is not written down now, so one `spawn` line goes into
`lineage.jsonl` ([`crowsnest.lineage.record_spawn()`](crowsnest.lineage.html.md#crowsnest.lineage.record_spawn); `lineage_path` is where,
a test’s `tmp_path` being why it is an argument), keeping the head of `prompt`
and the URLs and paths it names (`crowsnest.lineage.brief_of()`, #141). Its `name` is empty when this
command was not run from inside a session – the honest answer for a person at a shell
prompt – and the whole dict is `{}` only when the record could not be written.

**Model.** `model=None` (the default) is `spawn_model` from the config file, else
`DFLT_SPAWN_MODEL`; `''` passes no `--model`, so the account’s settings
decide, as every spawn did before #160.

**Permissions.** `permission_mode` picks the new session’s permission mode;
`None` (the default) means the spawning session’s own mode, else – from outside
any session – the config file’s `spawn_permission_mode`, else claude’s default
(`pick_permission_mode()`). A
session spawned by one running with `--dangerously-skip-permissions` therefore
starts that way too, exactly as before this was a choice; `'bypass'` asks for it
outright.

**Trust.** A folder the account has never opened stops the new session at Claude
Code’s workspace trust dialog, where it never registers. With one of this module’s
own spawners, `cwd` and every `add_dirs` entry are checked first
(`trusted()`) and an untrusted one raises `UntrustedFolder` naming it and
the one-time fix. `trust=True` – only ever a person’s explicit flag – records the
folders as trusted instead. So does `auto_trust` (`(folder) -> reason`, `""`
for none; default [`crowsnest.autotrust.checker()`](crowsnest.autotrust.html.md#crowsnest.autotrust.checker) over the config file’s
`[trust]` table, off unless the person named trust roots, #559) for each folder
it vouches for, and for the dialog in the pane when it vouches for `cwd`. A
caller’s `spawner` is not checked: it may run
elsewhere, where this machine’s record says nothing. When the registry never sees the
session, `peek` (`(name) -> str`; tmux’s pane by default) says what it displays,
and `how` carries that.

A name that a live session already carries is refused (`ValueError`): the name is
the address for everything after – `show`, `open`, a message – and two sessions
behind one name make all of them ambiguous, and write one ledger. Every configured
home is checked, not only the one the session starts in (crowsnest#42). So is a name
whose ledger file already belongs to a *different* name (`cn/xa` and `cn:xa`
share `cn-xa.md`). Pick another, a suffix will do.

**Memory.** `gate` (`(name, *, home, config)`) runs before anything starts and
raises to refuse; the default, with one of this module’s own spawners, is
[`crowsnest.guard.gate()`](crowsnest.guard.html.md#crowsnest.guard.gate) (a session cap and a `MemAvailable` floor, from the
config file’s `[guard]`). A caller’s `spawner` is gated only by a `gate` it
passes. Once the session registers, its process gets its OOM tier at once
([`crowsnest.guard.tier_of()`](crowsnest.guard.html.md#crowsnest.guard.tier_of)) rather than at the guard’s next tick.

`memory_max` (`"8G"`) is a hard limit on the session and all it starts, held by
the kernel ([`crowsnest.memlimit`](crowsnest.memlimit.html.md#module-crowsnest.memlimit), #723): what goes over it is stopped, and
nothing outside the session is touched. Left out, `pick_memory_max()` decides.
Where the limit cannot hold (no Linux systemd) the spawn is refused. A caller’s
`spawner` cannot take one: it may start the session on another machine.

`resume` continues that session id instead of starting a new one: same transcript,
same Remote Control link (measured, #171), `prompt` its next message.

**A machine that serves apps.** With one of this module’s own spawners, whatever the
`gate`, a new session on a machine whose `[guard] serves_apps` is true is refused
unless `for_app` (what it services) or `owner_asked` (the owner’s words) says why
it runs there: `crowsnest.guard.app_server_gate()`. A resume restores a session
that already ran and is not asked. Each reason given is recorded on the `spawn`
line’s `work`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.turns(session, `*`, last=5, before=None, home=None, all_homes=False, config=None)

The last `last` turns of a session, oldest first; `before=N` pages back from turn N.

Each turn’s `reply` is its last text, whole; `texts` is every text of the turn, in
order, a long one cut to its start (`TURN_TEXT_CHARS`, less when there are many).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.update_ledger(name, `*`, ledger_dir=None, restamp=False, \*\*fields)

Rewrite the named fields of one ledger and leave every other byte of it alone.

Each value is a string (one line, or several) or a sequence of strings (rendered as
bullets); `None` means *do not touch this field*, and `''` means *empty it*. A
field the file does not yet have is appended after the ones it does, above the free
part. The file is created from a template when it is missing.

`restamp` dates `state` now even when its words are unchanged (`archivable`: the
session just vouched for them, #393).

The page is read and written under a lock ([`crowsnest.locks.waited()`](crowsnest.locks.html.md#crowsnest.locks.waited)), since a
session’s Stop hook and its `crowsnest archivable` write the same one. A session
that edits its page itself takes no lock: a page that changed since it was read is
read again.

Raises `ValueError` on a name that is not one of `FIELDS` – a typo that
silently wrote nothing would be worse than a stack trace – and `OSError` when the
page is there and cannot be read: a new one would take its place.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### Modules

| [`account`](crowsnest.account.html.md#module-crowsnest.account)               | Which account a new session runs under, and which `claude` binary starts it.                                                                                                            |
|-------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`actions`](crowsnest.actions.html.md#module-crowsnest.actions)               | One generated line per Needs-you item: what the person must do, in at most eight words.                                                                                                 |
| [`activity`](crowsnest.activity.html.md#module-crowsnest.activity)             | What a session is doing right now, read from the tail of its transcript.                                                                                                                |
| [`afterclose`](crowsnest.afterclose.html.md#module-crowsnest.afterclose)         | After a waited-on issue closes, tell the sessions that were waiting on it (#215).                                                                                                       |
| [`aftercomment`](crowsnest.aftercomment.html.md#module-crowsnest.aftercomment)     | After a comment on an issue a session waits on, wake the session (#628).                                                                                                                |
| [`agents`](crowsnest.agents.html.md#module-crowsnest.agents)                 | Background sessions that wait on the person but hold no process (#187).                                                                                                                 |
| [`assistant`](crowsnest.assistant.html.md#module-crowsnest.assistant)           | Embedded assistants: sessions that are the model behind an application, not work.                                                                                                       |
| [`attention`](crowsnest.attention.html.md#module-crowsnest.attention)           | What the person did about each item the report shows: seen, put off, done, a note.                                                                                                      |
| [`autotrust`](crowsnest.autotrust.html.md#module-crowsnest.autotrust)           | Opt-in trust roots (#559): a spawn or revive trusts the person's own repositories.                                                                                                      |
| [`beacon`](crowsnest.beacon.html.md#module-crowsnest.beacon)                 | The resource guard's figures as beaconry notices, copied to where they are read.                                                                                                        |
| [`blocked`](crowsnest.blocked.html.md#module-crowsnest.blocked)               | What is free to proceed (crowsnest#85): openloops' `blocked_by` edges, cached.                                                                                                          |
| [`cadence`](crowsnest.cadence.html.md#module-crowsnest.cadence)               | A cadence: requests gathered, then one command run for all of them at most once a window.                                                                                               |
| [`canary`](crowsnest.canary.html.md#module-crowsnest.canary)                 | The canary: one synthetic message, end to end, through the gate a connector uses.                                                                                                       |
| [`cards`](crowsnest.cards.html.md#module-crowsnest.cards)                   | A card per issue in the digest: what to do, the recommendation, the command (#379).                                                                                                     |
| [`changeset`](crowsnest.changeset.html.md#module-crowsnest.changeset)           | Cross-repository change sets: validate the set together before any of it lands (#314).                                                                                                  |
| [`claims`](crowsnest.claims.html.md#module-crowsnest.claims)                 | A session's own "I can be archived" signal, kept by session id (#303).                                                                                                                  |
| [`closeout`](crowsnest.closeout.html.md#module-crowsnest.closeout)             | What a session that looks finished may still have to do: shown, never acted on.                                                                                                         |
| [`cloudevent`](crowsnest.cloudevent.html.md#module-crowsnest.cloudevent)         | An event line as a CloudEvent, and back (#180).                                                                                                                                         |
| [`config`](crowsnest.config.html.md#module-crowsnest.config)                 | The homes a roster covers, and the `claude` a spawn starts -- what a config file says.                                                                                                  |
| [`configget`](crowsnest.configget.html.md#module-crowsnest.configget)           | Read one value from the config file, from a shell, read-only (#526).                                                                                                                    |
| [`configset`](crowsnest.configset.html.md#module-crowsnest.configset)           | Write one setting into the config file, checked by the real reader (#581, #565).                                                                                                        |
| [`conflictwarn`](crowsnest.conflictwarn.html.md#module-crowsnest.conflictwarn)     | Early conflict warning: when a change opens as a PR, say what it will collide with (#305).                                                                                              |
| [`courier`](crowsnest.courier.html.md#module-crowsnest.courier)               | The console's courier with no LLM: carry an owner-served console store both ways.                                                                                                       |
| [`day`](crowsnest.day.html.md#module-crowsnest.day)                       | What every session did since a time, on every machine, as data and as Markdown (#186).                                                                                                  |
| [`dependsguard`](crowsnest.dependsguard.html.md#module-crowsnest.dependsguard)     | Land in order across repositories: refuse a merge whose declared dependencies are not in (#309).                                                                                        |
| [`digest`](crowsnest.digest.html.md#module-crowsnest.digest)                 | The digest: what the person has to do, one card per ask, as Markdown (#213).                                                                                                            |
| [`diskio`](crowsnest.diskio.html.md#module-crowsnest.diskio)                 | How much each process has written to disk, and how much disk swap takes (#381).                                                                                                         |
| [`edits`](crowsnest.edits.html.md#module-crowsnest.edits)                   | Which repositories a session changes besides the one it was started in (#387).                                                                                                          |
| [`egress`](crowsnest.egress.html.md#module-crowsnest.egress)                 | The page's sanitiser, made safe against text that an earlier clip has already cut (#83).                                                                                                |
| [`envelope_cache`](crowsnest.envelope_cache.html.md#module-crowsnest.envelope_cache) | A cached openloops envelope: asked for at most once per `every`, read by the page.                                                                                                      |
| [`eventlog`](crowsnest.eventlog.html.md#module-crowsnest.eventlog)             | The event log: one append-only plain file that says what happened across the fleet.                                                                                                     |
| [`find`](crowsnest.find.html.md#module-crowsnest.find)                     | Find one item by what one remembers of it: a word, a name, an id's start, a day (#332).                                                                                                 |
| [`gatehost`](crowsnest.gatehost.html.md#module-crowsnest.gatehost)             | What a gate run needs of the machine, and whether the machine is what failed it (#717).                                                                                                 |
| [`generated`](crowsnest.generated.html.md#module-crowsnest.generated)           | One loop for the texts a model makes: ask for what is out of date, keep what comes back.                                                                                                |
| [`ghclaims`](crowsnest.ghclaims.html.md#module-crowsnest.ghclaims)             | A session says on GitHub which issue or PR it is working on (ADR 0002).                                                                                                                 |
| [`gists`](crowsnest.gists.html.md#module-crowsnest.gists)                   | Gists for *Your questions* (#129): each question in a few words, and the answer it got.                                                                                                 |
| [`groupings`](crowsnest.groupings.html.md#module-crowsnest.groupings)           | Which group a session belongs to: its theme, its project, or the session that started it.                                                                                               |
| [`guard`](crowsnest.guard.html.md#module-crowsnest.guard)                   | Keep a machine's sessions inside its memory: a spawn gate, a reaper, and OOM tiers (#171).                                                                                              |
| [`halves`](crowsnest.halves.html.md#module-crowsnest.halves)                 | The half-page answer of a question card (#234): the reply itself, or a condensed one.                                                                                                   |
| [`history`](crowsnest.history.html.md#module-crowsnest.history)               | The guard's metrics history: one JSON line per resource tick, kept for capacity planning.                                                                                               |
| [`hook`](crowsnest.hook.html.md#module-crowsnest.hook)                     | The push half of the stream: what Claude Code's own hooks tell crowsnest.                                                                                                               |
| [`inboxes`](crowsnest.inboxes.html.md#module-crowsnest.inboxes)               | One inbox across machines: what waits on the owner elsewhere, on the page they open first.                                                                                              |
| [`increments`](crowsnest.increments.html.md#module-crowsnest.increments)         | Facts read from a transcript once, then only from what was appended to it.                                                                                                              |
| [`init`](crowsnest.init.html.md#module-crowsnest.init)                     | Everything a crowsnest session needs before it can be one, set up in one command.                                                                                                       |
| [`intents`](crowsnest.intents.html.md#module-crowsnest.intents)               | Queue a console intent from the command line, and read back what became of it (#192).                                                                                                   |
| [`jsonl`](crowsnest.jsonl.html.md#module-crowsnest.jsonl)                   | Decode one line of a JSONL file: orjson where it provably agrees with `json.loads`.                                                                                                     |
| [`keep`](crowsnest.keep.html.md#module-crowsnest.keep)                     | Keep a session running: the lookout's supervisor, one cheap tick at a time (#561).                                                                                                      |
| [`labels`](crowsnest.labels.html.md#module-crowsnest.labels)                 | Labels on inbox items: put an ask or an answer out of view, or keep it close, without deleting it.                                                                                      |
| [`lander`](crowsnest.lander.html.md#module-crowsnest.lander)                 | The standing lander: one per repository, it batches the changes handed to it, validates each batch once with mergeset, and squash-lands each change in mergeset's order (#304).         |
| [`ledger`](crowsnest.ledger.html.md#module-crowsnest.ledger)                 | The ledger: the durable page a session leaves for the watcher, one file per session.                                                                                                    |
| [`ledger_mirror`](crowsnest.ledger_mirror.html.md#module-crowsnest.ledger_mirror)   | Carry this machine's ledgers to the page that shows them, with no session remembering to.                                                                                               |
| [`lineage`](crowsnest.lineage.html.md#module-crowsnest.lineage)               | Who started whom: the spawn graph, as data.                                                                                                                                             |
| [`links`](crowsnest.links.html.md#module-crowsnest.links)                   | References in a session's own words, turned into links you can click.                                                                                                                   |
| [`live`](crowsnest.live.html.md#module-crowsnest.live)                     | What a published page may know about the sessions *now*: one small document, and a recap.                                                                                               |
| [`local_app`](crowsnest.local_app.html.md#module-crowsnest.local_app)           | One local web app for the fleet's pages, live, installable as an app (#582).                                                                                                            |
| [`locks`](crowsnest.locks.html.md#module-crowsnest.locks)                   | One process at a time: a file lock for a tick (the lander, a cadence), and one that waits its turn, for a file two processes rewrite.                                                   |
| [`login`](crowsnest.login.html.md#module-crowsnest.login)                   | Is Claude Code logged in, as a session started from here would be? (#718)                                                                                                               |
| [`mdlite`](crowsnest.mdlite.html.md#module-crowsnest.mdlite)                 | A small, safe markdown to HTML renderer for a session's reply (#234).                                                                                                                   |
| [`memlimit`](crowsnest.memlimit.html.md#module-crowsnest.memlimit)             | A hard memory limit for a whole session, held by the kernel (#723).                                                                                                                     |
| [`memory`](crowsnest.memory.html.md#module-crowsnest.memory)                 | What each live session holds in memory: its process tree's resident size (#516).                                                                                                        |
| [`messages`](crowsnest.messages.html.md#module-crowsnest.messages)             | Messages one session sent another with Claude Code's own `SendMessage` (#218).                                                                                                          |
| [`modelscreen`](crowsnest.modelscreen.html.md#module-crowsnest.modelscreen)       | A model screen for the courier's owner-source messages: it can only tighten (#434).                                                                                                     |
| [`offload`](crowsnest.offload.html.md#module-crowsnest.offload)               | Moving work off an overloaded box (#635).                                                                                                                                               |
| [`open`](crowsnest.open.html.md#module-crowsnest.open)                     | Bring a live session's terminal to the front, or say where it runs.                                                                                                                     |
| [`overlap`](crowsnest.overlap.html.md#module-crowsnest.overlap)               | Overlap check at dispatch: before work is handed out, say what in flight it will run into (#306).                                                                                       |
| [`owed`](crowsnest.owed.html.md#module-crowsnest.owed)                     | What the person owes their sessions: the open `manual-task` issues openloops lists.                                                                                                     |
| [`ownermark`](crowsnest.ownermark.html.md#module-crowsnest.ownermark)           | The owner's mark: a signature that says an intent came by its source's own path (#486).                                                                                                 |
| [`ownwork`](crowsnest.ownwork.html.md#module-crowsnest.ownwork)               | What work a session made itself, and whether that work has landed (#198).                                                                                                               |
| [`pace`](crowsnest.pace.html.md#module-crowsnest.pace)                     | Hold the weekly usage to an even line, pausing and resuming lanes (#249).                                                                                                               |
| [`page_server`](crowsnest.page_server.html.md#module-crowsnest.page_server)       | The crow's nest page server: the pages each machine pushes, and the page's document store.                                                                                              |
| [`paths`](crowsnest.paths.html.md#module-crowsnest.paths)                   | Where crowsnest keeps what is not code: the data directory, and nothing else.                                                                                                           |
| [`plaincommand`](crowsnest.plaincommand.html.md#module-crowsnest.plaincommand)     | Refuse a shell command that would stop on a question nobody is there to answer.                                                                                                         |
| [`pressure`](crowsnest.pressure.html.md#module-crowsnest.pressure)             | Memory pressure: when the machine runs short, propose closing the finished sessions (#216).                                                                                             |
| [`prompt`](crowsnest.prompt.html.md#module-crowsnest.prompt)                 | What a session has typed and not sent: read off its tmux pane (#377).                                                                                                                   |
| [`publish`](crowsnest.publish.html.md#module-crowsnest.publish)               | Deliver the report page to a place its owner can open from anywhere -- by their route, not ours.                                                                                        |
| [`question_pages`](crowsnest.question_pages.html.md#module-crowsnest.question_pages) | Read-only pages of the sessions that hold an answer you have not read (#235).                                                                                                           |
| [`questions`](crowsnest.questions.html.md#module-crowsnest.questions)           | Your questions: what the person asked their sessions, and what each answered (#129).                                                                                                    |
| [`queues`](crowsnest.queues.html.md#module-crowsnest.queues)                 | Queue status: one small JSON file per lander, and the reader behind `crowsnest queue` (#201).                                                                                           |
| [`readback`](crowsnest.readback.html.md#module-crowsnest.readback)             | The owner's yes to words read back to them, carried inside a message their mark covers.                                                                                                 |
| [`recent`](crowsnest.recent.html.md#module-crowsnest.recent)                 | Recent sessions (#514): one record per closed session, to find it again and go back.                                                                                                    |
| [`records`](crowsnest.records.html.md#module-crowsnest.records)               | crowsnest's items as records for a retrieval index, so a search across tools finds them.                                                                                                |
| [`refstate`](crowsnest.refstate.html.md#module-crowsnest.refstate)             | What a referenced issue or pull request is now: open or closed, and its title.                                                                                                          |
| [`registry`](crowsnest.registry.html.md#module-crowsnest.registry)             | Who is alive right now, read from the registry Claude Code keeps while a session runs.                                                                                                  |
| [`relations`](crowsnest.relations.html.md#module-crowsnest.relations)           | What relates to what: the sessions and the things they touch, as one typed graph.                                                                                                       |
| [`relations_page`](crowsnest.relations_page.html.md#module-crowsnest.relations_page) | The relations graph as a page: one self-contained file, three lenses over one document.                                                                                                 |
| [`repeats`](crowsnest.repeats.html.md#module-crowsnest.repeats)               | An ask said again, with nothing said to the session in between, is not news (#810).                                                                                                     |
| [`report`](crowsnest.report.html.md#module-crowsnest.report)                 | The live roster as one self-contained HTML page: no stylesheet, script, font, or request to anywhere.                                                                                   |
| [`resources`](crowsnest.resources.html.md#module-crowsnest.resources)           | The resource guard (#381): load, memory and disk, with the Claude sessions' share of each.                                                                                              |
| [`rows`](crowsnest.rows.html.md#module-crowsnest.rows)                     | How an item's row is built and hashed: one value, taken whole by every surface that pins it.                                                                                            |
| [`said`](crowsnest.said.html.md#module-crowsnest.said)                     | When the thing an item quotes was said: its own time, taken from its own source.                                                                                                        |
| [`schedule`](crowsnest.schedule.html.md#module-crowsnest.schedule)             | Scheduled sessions: a named session started on a calendar, by whenthen (#225).                                                                                                          |
| [`secondyes`](crowsnest.secondyes.html.md#module-crowsnest.secondyes)           | A second yes: a session asking its person to say again, typed in that session, what they already said yes to elsewhere (their own conversation with their assistant, a marked message). |
| [`session_logs`](crowsnest.session_logs.html.md#module-crowsnest.session_logs)     | The log of each session as documents a page loads: what it told the person, by day.                                                                                                     |
| [`skills`](crowsnest.skills.html.md#module-crowsnest.skills)                 | The agent-facing surface: the skills, the subagent, and the command that installs them.                                                                                                 |
| [`spellings`](crowsnest.spellings.html.md#module-crowsnest.spellings)           | The same shell command, spelled so that the folders it reached can be read off it.                                                                                                      |
| [`staging`](crowsnest.staging.html.md#module-crowsnest.staging)               | A folder of files made here before they are sent: one run at a time, whole files only.                                                                                                  |
| [`standing`](crowsnest.standing.html.md#module-crowsnest.standing)             | Standing watches: a session's recurring prompt, kept by whenthen instead of the session.                                                                                                |
| [`switchboard`](crowsnest.switchboard.html.md#module-crowsnest.switchboard)       | The switchboard: any session or plain process messages a live session, with no model turn.                                                                                              |
| [`synopsis`](crowsnest.synopsis.html.md#module-crowsnest.synopsis)             | A group's synopsis: a few lines on what needs the person, what is working, what finished.                                                                                               |
| [`tellings`](crowsnest.tellings.html.md#module-crowsnest.tellings)             | What a message to the person says, read by rules: its parts, and the kinds of each.                                                                                                     |
| [`themes`](crowsnest.themes.html.md#module-crowsnest.themes)                 | Which theme each session belongs to: the person's `[themes]` table first, then what the row itself says (the action-first pass, C1).                                                    |
| [`told`](crowsnest.told.html.md#module-crowsnest.told)                     | What one session told the person: its messages in order, and the asks among them.                                                                                                       |
| [`tools`](crowsnest.tools.html.md#module-crowsnest.tools)                   | The operations, as plain functions: JSON-able arguments in, JSON-able dicts out.                                                                                                        |
| [`tree`](crowsnest.tree.html.md#module-crowsnest.tree)                     | The spawn forest as a picture: laid out in Python, drawn as inline SVG.                                                                                                                 |
| [`triage`](crowsnest.triage.html.md#module-crowsnest.triage)                 | Which sessions need you, which are safe to close, and which are still going.                                                                                                            |
| [`usage`](crowsnest.usage.html.md#module-crowsnest.usage)                   | Read the weekly usage a token burn paces on, from the status-line log (#207).                                                                                                           |
| [`usage_track`](crowsnest.usage_track.html.md#module-crowsnest.usage_track)       | The value of a usage week that began again before its time, among readings of the week before.                                                                                          |
| [`vanished`](crowsnest.vanished.html.md#module-crowsnest.vanished)             | Sessions that vanished without crowsnest closing them (#646).                                                                                                                           |
| [`waitpush`](crowsnest.waitpush.html.md#module-crowsnest.waitpush)             | One push when a session starts waiting for its person (#650).                                                                                                                           |
| [`watch`](crowsnest.watch.html.md#module-crowsnest.watch)                   | A stream of what changed, so a monitor is told instead of made to poll.                                                                                                                 |
| [`words`](crowsnest.words.html.md#module-crowsnest.words)                   | The words crowsnest prints for its places, each defined once.                                                                                                                           |
