# crowsnest.courier

The console’s courier with no LLM: carry an owner-served console store both ways.

A page published with a console store ([`crowsnest.report.ConsoleStore`](crowsnest.report.html.md#crowsnest.report.ConsoleStore)) writes what
its buttons do into that store, on its owner’s server, behind their login. This module is
the other end (crowsnest#111). A scheduler (launchd, cron, a systemd timer) runs
[`tick()`](#crowsnest.courier.tick) once a minute as its own job: chained after `crowsnest publish`, it would
wait out every slow publish, and the messages with it (crowsnest#226). Each tick does five
things:

1. Pull the store’s `attention` and `intents` into a local mirror.
2. Take the attention documents into this machine’s attention store, last write winning
   by `updated_at` ([`crowsnest.attention.import_docs()`](crowsnest.attention.html.md#crowsnest.attention.import_docs)), and write back what
   changed here since the last tick.
3. Answer each queued intent it can answer from disk: `recap` from the session’s own
   files, `refresh` by saying the page is republished every tick. Hand the rest (`ask`,
   `tell`, `start`) to a Claude session by appending an `intent` line to the event
   log, which `crowsnest watch` streams. A session is woken only for an intent that needs
   judgment. It answers with [`answer()`](#crowsnest.courier.answer), and the next tick carries the answer.
4. Write `live/roster` and `console/heartbeat`.
5. Push the mirror back, never over a document the page wrote since the pull.

The store is one JSON file per document, `<root>/<collection>/<id>.json`, holding the
document itself: the same files the server’s routes read and write. `copy=` is how a
collection moves between two roots, `(src, dst, collection) -> None`, newer wins:
[`rsync_copy()`](#crowsnest.courier.rsync_copy) for a `[user@]host:path` (bounded, never prompting, as
[`crowsnest.publish`](crowsnest.publish.html.md#module-crowsnest.publish) sends the page), [`dir_copy()`](#crowsnest.courier.dir_copy) for a directory.

An `answer` is a line this module wrote or one a session wrote through [`answer()`](#crowsnest.courier.answer),
never a command’s output: the page shows it to whoever can open it. One exception, held
actions ([`tick()`](#crowsnest.courier.tick), `actions`): the answer of a command the owner configured and
approved carries one line of what it printed (the first of its stdout when it succeeded,
the last of its stderr, else the first of its stdout, when it failed), stripped of
control, format and private-use characters, sanitised and clipped as every answer is, and
replaced whole by `done` / `the action failed (exit N)` when it holds a run of
`KEY_RUN` or more characters of the action’s key, in any case.

### Module Attributes

| [`COLLECTIONS`](#crowsnest.courier.COLLECTIONS)   | Every collection a console store holds; the page reads all four.   |
|----------------------------------------------------------------|--------------------------------------------------------------------|
| [`PULLED`](#crowsnest.courier.PULLED)        | The ones the page writes, which a tick pulls.                      |

### Functions

| [`all_mirrors`](#crowsnest.courier.all_mirrors)([config])                           | The mirrors of the stores this machine's config names (`[courier] remote` and `actions_store`): what a session's answer, or the approvals listing, looks through.                                            |
|--------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`answer`](#crowsnest.courier.answer)(intent, text, \*[, status, mirror, now]) | Write a session's one-line answer to a handed intent; the next tick carries it.                                                                                                                              |
| [`dflt_copy`](#crowsnest.courier.dflt_copy)(remote)                               | rsync over ssh for a `[user@]host:path`, a directory copy for anything else.                                                                                                                                 |
| [`dflt_mirror`](#crowsnest.courier.dflt_mirror)([store])                            | Where a tick keeps its copy of `store`: `<data dir>/courier/mirrors/<its key>` (`store_key()`).                                                                                                              |
| [`dir_copy`](#crowsnest.courier.dir_copy)(src, dst, collection)                  | Copy `src/collection/*.json` into `dst/collection/`, each only when newer.                                                                                                                                   |
| [`mirrors_here`](#crowsnest.courier.mirrors_here)([config])                          | Every mirror on this machine: those of the stores its config names now (`[courier] remote`, then `actions_store`), then any other a courier here has kept, the one from before there was one per store last. |
| [`rsync_copy`](#crowsnest.courier.rsync_copy)(src, dst, collection)                | Copy one collection between two roots, one of them `[user@]host:path`, by rsync.                                                                                                                             |
| [`tick`](#crowsnest.courier.tick)(remote, \*[, mirror, copy, home, ...])     | Carry the console store at `remote` both ways once; the summary of what moved.                                                                                                                               |

### crowsnest.courier.COLLECTIONS *= ('attention', 'intents', 'live', 'console')*

Every collection a console store holds; the page reads all four.

### crowsnest.courier.PULLED *= ('attention', 'intents')*

The ones the page writes, which a tick pulls. `live` and `console` are only ever
written here.

### crowsnest.courier.all_mirrors(config=None)

The mirrors of the stores this machine’s config names (`[courier] remote` and
`actions_store`): what a session’s answer, or the approvals listing, looks
through.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)]

### crowsnest.courier.answer(intent, text, `*`, status='done', mirror=None, now=None)

Write a session’s one-line answer to a handed intent; the next tick carries it.

`status` is `done` or `failed`. The text is kept to one line of at most
`ANSWER_LIMIT` characters, scrubbed of credentials and home paths before it is
clipped. It is published to whoever can open the page, so it
says what happened in the page’s own terms, never a command’s output.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.courier.dflt_copy(remote)

rsync over ssh for a `[user@]host:path`, a directory copy for anything else.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`None`](https://docs.python.org/3/builtins/constants.html#None)]

### crowsnest.courier.dflt_mirror(store=None)

Where a tick keeps its copy of `store`: `<data dir>/courier/mirrors/<its
key>` (`store_key()`). The mirror kept before mirrors were per store
(`<data dir>/courier/mirror`) is moved there, state and all, by the first store
that ticks with none of its own (the store it served, on a machine that has one
courier). Without `store`,
that old place (what [`all_mirrors()`](#crowsnest.courier.all_mirrors) still searches).

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.courier.dir_copy(src, dst, collection)

Copy `src/collection/*.json` into `dst/collection/`, each only when newer.

A missing source collection is nothing to copy. Times are kept, so a copy is never
newer than what it copied.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.courier.mirrors_here(config=None)

Every mirror on this machine: those of the stores its config names now
(`[courier] remote`, then `actions_store`), then any other a courier here has kept,
the one from before there was one per store last. A read: unlike [`dflt_mirror()`](#crowsnest.courier.dflt_mirror) it moves and makes nothing, and a folder this
process may not list holds none.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)]

### crowsnest.courier.rsync_copy(src, dst, collection)

Copy one collection between two roots, one of them `[user@]host:path`, by rsync.

`--update` keeps whichever copy is newer, so a push never replaces a document the
page wrote after the pull. A collection the far side does not have yet is nothing to
pull, and a push makes it, with every directory above it.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.courier.tick(remote, `*`, mirror=None, copy=None, home=None, all_homes=False, config=None, store=None, events_path=None, now=None, recap=None, live=None, deliver_intents=False, deliver_sources=('console',), watcher=(), lookouts=None, hold=datetime.timedelta(seconds=3600), find=None, deliver=None, record=None, approve_sources=(), approve_hold=datetime.timedelta(seconds=43200), announce=None, approve_url='', approve_reveal=False, owner_sources=(), owner_keys=None, page_key='', mark_destination='', read_back_yes=False, screen=None, burst=0, limiter=(), deliver_hosts=None, deliver_command='crowsnest', started=None, actions=None, run_action=None, action_timeout=60.0, only_actions=False, foreign_margin=None)

Carry the console store at `remote` both ways once; the summary of what moved.

`mirror` defaults to this store’s own ([`dflt_mirror()`](#crowsnest.courier.dflt_mirror)), and a push carries
back only the documents this tick (or a session’s [`answer()`](#crowsnest.courier.answer)) wrote
(`push_outbox()`), never a copy it only read, so two couriers may carry one
store. `only_actions` makes this an **actions-only pass** (`[courier]
actions_store`): it reads the intents only, takes up only the held actions this
courier owns and the Approve, Decline and Withdraw documents that name them, and
writes nothing else (no attention, no live status, no limits, no message).

**Which actions are this courier’s.** An action names the courier that owns it
(`action.courier`, `courier_id()`, written by `intent hold` from the
marker). A tick leaves an action that names another courier out whole: it never
writes it, never holds, fails, runs, expires or sweeps it, keeps no state for it,
and leaves the Approve, Decline and Withdraw documents that name it untouched
(still queued, for their courier). The one exception, in a normal tick only: such an
action still waiting (never held, or held and pending) past its owner’s deadline (its
`approval.expires_at`, else its `at` plus `MAX_APPROVE_HOURS`; with neither it
is left) and `foreign_margin` (default `max(approve_hold,
ACTION_FOREIGN_MARGIN_MIN_S)`) is expired with its taps, since its courier is gone
or lost its id; nothing runs and no key is read, and its owner, still running,
expired it first. A card failed here also settles its approval (state `failed`). An action that names
no courier is carried as before, except by an actions-only pass. One that names
this courier but has no command here (its actions moved to `actions_store`, or
were taken out) is failed with its taps (`ACTION_MOVED`), and one whose
courier is not a courier id belongs to nobody: a normal tick fails it
(`NOT_AN_ACTION`).

`started` (`(session, intent) -> bool`, default `started_in_transcript()`)
says whether a session a message was delivered to has begun a turn on it: each tick
asks it, for `STARTED_WINDOW` after delivery, of every message delivered and
not yet seen started, and the first yes writes `started_at` and says so in the
answer (#561). Only a message delivered by this courier, with `delivered_to`.

`remote` is the store’s root, `[user@]host:path` or a directory. `home` /
`all_homes` / `config` are the roster’s, as for the page, so a recap names the
same sessions the page does. `store` is the attention store (its default when
`None`). `recap` and `live` default to [`crowsnest.tools.recap()`](crowsnest.tools.html.md#crowsnest.tools.recap) and
[`crowsnest.tools.live()`](crowsnest.tools.html.md#crowsnest.tools.live), and exist so a test need not read real sessions.

Two jobs beyond carrying, both off by default, so a tick does what it always did
unless the config file’s `[courier]` table turns them on (read by
`crowsnest.tools.courier()`):

- `deliver_intents` posts an `ask` or `tell` intent straight to the live
  session it names (`_route()`), holding it while that session is busy or
  waiting, for at most `hold`. A `start`, an intent for a session that is gone
  or has no inbox here, and one held past `hold` go to the watching session as
  before. Only intents from `deliver_sources` (default: the page’s own) are
  posted; the rest go to the watching session, which reads them first. `find` resolves a name to a live session (default
  `exact_session()` over this tick’s homes: a whole name or id, never a
  > prefix) and `deliver` is the switchboard’s transport, `(session, text)`.
- `watcher` names the watching session (exact names, first live one wins). What
  is handed to the watching session is then also posted to it through the
  switchboard, held while none can take it, instead of only written to the event
  log, where it waits for a `crowsnest watch` that may not be running.
- `lookouts`, a callable returning live sessions, is tried after the names, so a
  lookout that was replaced and renamed still gets what is handed to it with no
  config change (`lookout_sessions()` is the default `crowsnest.tools.courier()`
  gives when `watcher` is set; `None` is names only).
- `record`, when given, appends the registry’s changes to the event log
  ([`crowsnest.eventlog.record_changes()`](crowsnest.eventlog.html.md#crowsnest.eventlog.record_changes) is the one to give).
- `approve_sources` names the sources whose `tell` or `ask` (one with some text)
  is held for the owner’s tap on the page instead of going to the watching session
  (#137). It is held with `delivery: approval` and an `approval` field, shown on
  the page with its exact text and target, and `announce(title, body)` (a push that
  returns whether it went; never the text itself) is called once per held intent. The
  page’s Approve is a `kind: approve` document of source `console` naming the
  intent and repeating its session and text; only a decision that matches the held
  intent exactly delivers it, signed by the connector that wrote it and marked as approved by the owner on the page (#285), and one not decided within
  `approve_hold` expires, never delivered. Approval wins over `deliver_sources`
  and over the watcher. Which intents were approved is kept in this machine’s own
  state, never in a document, so no stored field can approve itself.
- `approve_url` is the page holding the card: a held intent’s status line names it
  (`AWAITING_AT`), so a voice model reading `intent status` can say where to
  tap. Held intents whose line predates it get the new line on the next tick.
- `announce(title, body, link=...)` is the push; `link` opens one card. With
  `approve_reveal` the asking push carries the target and the start of the text
  (`push_body()`) and the outcome push the target and its answer; without, both
  are content-free. A push is also sent for each outcome: delivered, declined,
  expired, approved but not (yet) delivered.
- `owner_sources` names the sources whose messages speak for the owner, because they
  come from the owner’s own conversation (claude.ai’s connector), proven by its mark
  when `owner_keys` holds the source’s key: delivered
  straight (they must also be in `deliver_sources`), signed with `OWNER_NOTE`,
  and `lookout` reaches the watching session. `screen(doc)` (default
  `default_screen()`) runs first and may answer `"hold"` (held for the page’s
  > Approve, as an `approve_sources` message is) or `"refuse"` (failed, nothing sent).

  The screen, the card and the session all see one text (`screened_text()`).
  The courier cannot see whether the client asked: the sending tool must never be set
  to allow without asking, and the screen is the floor, not the gate.
- A `kind: withdraw` document (`WITHDRAW`) from the source that queued an
  intent, or from the page, settles that intent `withdrawn` while it is still queued
  or waiting for a tap; nothing is sent. It can never approve.
- An approved `ask` or `tell` addressed to a name `is_lookout_name()` takes that is
  no live session’s goes to the watching session (`watcher`, then `lookouts`).
- **The hourly limit** (#288): a queued message that carries a `rate`
  (its sender’s hourly limit, pinned by [`crowsnest.intents.put()`](crowsnest.intents.html.md#crowsnest.intents.put)) is released
  only while its source has room: at most that many released in the last hour, oldest
  first by `at`, so a later message never overtakes an earlier one. The rest keep
  waiting, `queued`, their status line giving their place in the queue
  (`rate_line()`). A `kind: limit` document ([`crowsnest.intents.limit()`](crowsnest.intents.html.md#crowsnest.intents.limit))
  changes a source’s limit, kept in this machine’s state: a lower limit, or `0`
  (pause), applies at once; a higher one is held for the page’s Approve like a held
  message, and applies only on that tap. Every change is pushed (`announce`).
- `burst` (#290), when above 0, also holds each of those sources to at most
  `burst` (a whole number, or a `{source: n}` table whose `*` entry is the
  default and whose `0` entry turns a source off) released in any minute (`crowsnest.intents.BURST_WINDOW`), counted
  from the same release times: the rest wait in the same queue, oldest first, and
  their status line names both limits. It bounds what reaches a session: a released
  message held for a busy session is delivered later only while its source has
  burst room, and spends that room only when it goes. `0` (the default) is
  off. It is this machine’s setting (`[courier] burst_per_minute`): no document
  changes it.
- `limiter` (#435) holds rules (`Rule`) that run before the hourly limit
  and the burst (`rate_rule()`, always last): each sees one source’s queue,
  oldest first, and names the messages that wait, with their line (which always
  carries `crowsnest.intents.QUEUE_MARK`); a rule that fails holds the rest
  of that queue back. A held-back message takes no room, so the ones behind it may
  go. `per_session()` is the first such rule. With a rule given, the courier
  also keeps each session’s release times per source (`Ledger`). Empty (the
  default): a tick releases as before. A release whose message sends nothing (the
  screen refused it, its routing failed) gives its room back, whatever the rules;
  one held for the owner’s tap keeps it.
- `deliver_hosts` (#284) maps a home’s name (a synced copy of another machine’s
  sessions) to the ssh destination of that machine: a message for a session there is
  delivered over ssh ([`crowsnest.switchboard.via_hosts()`](crowsnest.switchboard.html.md#crowsnest.switchboard.via_hosts), running
  `deliver_command post`), whose far side makes every check again against its own
  records. Empty (the default): a session on another machine is refused, as before,
  and what was meant for it goes to the watching session. Only this machine’s
  configuration names a host; no document can.
- `actions` (`[courier.actions]`, `check_actions()`) maps a name to a command
  and its arguments: **held actions**, on Linux and macOS only (refused on Windows,
  `ACTIONS_POSIX_ONLY`). They need `page_key`: without the page’s
  > mark an approve is taken on its `source` field, which any local process can
  > write. At each tick the courier says, in the store’s key folder
  > (`mark_courier()`), which actions it carries, so `intent hold` refuses when no
  > courier here carries the store with that action. A `kind: action` document
  > ([`crowsnest.intents.hold_action()`](crowsnest.intents.html.md#crowsnest.intents.hold_action)) names one of these names, never a command,
  > and is always held for the owner’s tap at the next tick, with its text as written
  > (through `shown_text()`, which keeps line breaks), the push titled

  `ACTION_TITLE` and never carrying the text, whatever `approve_reveal` says.

  It meets no screen, limiter or rate limit and counts against no source’s hour.
  Its **key** is a secret (whoever holds it can make the tool act): it is never in a
  document, the mirror, this state, a log line or a push, only in the store’s key
  folder (`action_keys_dir()`, under the home folder), read when the command runs
  and removed once the action is settled for good; each tick removes any key file
  older than `ACTION_KEY_SWEEP_AGE_S` whose document is here and settled, or
  older than the approval window plus `ACTION_ORPHAN_WAIT_S` whatever it says. An action
  whose name this courier has no command for, whose key is not in that folder, or
  whose id is not the one its name and key give, is settled `failed` and never
  held. Only the page may withdraw one. On an approve that passes every proof a
  message’s does (the page’s mark, pending, not expired, the same text), its answer
  reads `ACTION_SOON` (then `ACTION_RUNNING` while an earlier run lives)
  and the courier runs `run_action` (default `run_command()`) after the tick’s
  messages, while the tick has spent less than `ACTION_TICK_BUDGET_S` seconds
  on actions: the command with the key as its last argument and the approved text on
  stdin, no shell, in a process group of its own killed after `action_timeout`
  seconds (at most `ACTION_TICK_BUDGET_S`). Exit 0 settles it `done`; exit
  `EX_TEMPFAIL` (75) means busy or temporary, outcome unknown; any other exit
  > settles it `failed`: that is the tool’s answer, and final. A run whose outcome
  > cannot be known (a timeout, exit 75, a command that could not start, a courier
  > that stopped mid-run) is started again on a later tick, no sooner than
  > `action_timeout` after the previous start, at most

  `ACTION_ATTEMPTS` times in all, then settled failed (`ACTION_UNKNOWN`).

  A run is recorded as `running` in this state before it starts, then with its
  process’s pid and start time: while that process lives (that pid with that start,
  so a reused pid is never taken for it; that pid at all when its start could not be
  read) no tick starts another, however old it is,
  up to `ACTION_ORPHAN_WAIT_S`, after which the action is settled failed
  (`ACTION_UNKNOWN`). A tick signals only the process group it started itself
  in that call (on its own timeout), never one recorded by an earlier tick. A
  decline, an expiry or a withdrawal runs nothing.
  **What a command printed** is the one exception to “an answer is never a command’s
  output”: the first non-empty line of its stdout (done), or the last non-empty line
  of its stderr, else the first of its stdout (failed), stripped of control, format
  and private-use characters, sanitised and clipped as every answer is, and dropped
  whole (the answer reads `done` / `the action failed (exit N)`) when, compared on
  letters and digits only and in any case, it holds `KEY_RUN` or more
  consecutive characters of the key.
  **The command’s contract**: the key is its last argument; the text on stdin is
  the text the owner approved, as the card showed it (normalised by
  `shown_text()`), so a tool must not compare it byte for byte with its own copy;
  > exit 0 means done, and its first output line is shown on the page; exit 75 means
  > “busy or temporary”: a tool that finds its own per-key lock held either waits or
  > exits 75, and any other non-zero exit is its final answer; it runs as the courier’s
  > user, with the courier’s environment and no shell; it must be idempotent for a
  > key, and safe under two calls at once with one key (its own per-key lock), because
  > a run whose outcome was not recorded is started again once the earlier process is
  > gone. A run whose outcome was recorded is never started again. Losing the courier’s
  > state allows a replay of an approve inside its mark’s day, as for messages; the
  > command’s idempotence is what bounds it. The key is an argument of `intent hold`
  > and of the command, so other processes of the same user can see it while those
  > run: this protects against callers confined to a tool surface, not against local
  > processes of the same user (as for marks). A name maps to a command only in this
  > machine’s config, never in a document; [`crowsnest.intents.put()`](crowsnest.intents.html.md#crowsnest.intents.put) (what a
  > confined connector calls) can write neither an `action` nor an `approve`;
  > nothing runs without an approve.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
