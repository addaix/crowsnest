# crowsnest.tools

The operations, as plain functions: JSON-able arguments in, JSON-able dicts out.

This is the single list every surface dispatches from. The CLI renders these; an MCP
server or an HTTP endpoint would reference them by name and get the same dicts. Nothing
here prints, exits, or knows which surface called it.

```pycon
>>> roster(home='/nonexistent-dir-for-doctest')['counts']
{'waiting': 0, 'busy': 0, 'shell': 0, 'idle': 0, 'other': 0}
```

### Functions

| [`attention_export`](#crowsnest.tools.attention_export)(\*[, since, store])               | Every attention record as its document, oldest change first; `since` (an ISO time or date) keeps only those changed after it.                                                                                                                                                                 |
|-----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`attention_import`](#crowsnest.tools.attention_import)(docs, \*[, store])                | Take attention documents into the store, last write winning by `updated_at`.                                                                                                                                                                                                                  |
| [`backfill_lineage`](#crowsnest.tools.backfill_lineage)(\*[, home, all_homes, ...])       | Recover parentage from transcripts, once, and write it into the lineage log.                                                                                                                                                                                                                  |
| [`brief`](#crowsnest.tools.brief)(session, \*[, home, all_homes, config, ...]) | openloops' digest for one live session: what it has been doing, dated, in its words.                                                                                                                                                                                                          |
| [`close`](#crowsnest.tools.close)(names, \*[, apply, archivable, home, ...])   | Close the named sessions (whole name or id), each through the reaper's checks.                                                                                                                                                                                                                |
| [`done`](#crowsnest.tools.done)(session, \*[, home, all_homes, config, ...])  | Mark `session`'s item handled: hidden until what it asks for changes.                                                                                                                                                                                                                         |
| [`finished`](#crowsnest.tools.finished)(\*[, idle_hours, home, config, ...])      | Which sessions look finished (ledger says done), which to review (it says nothing) and which ask the person something in their last message (kept), with the `crowsnest close` line for the finished.                                                                                         |
| [`guard_tick`](#crowsnest.tools.guard_tick)(\*[, home, config, nice, lock])         | The OOM pass, then the reaper in the mode `[guard] reap` names (report by default).                                                                                                                                                                                                           |
| [`guard_units`](#crowsnest.tools.guard_units)(\*[, to, force, running])              | The systemd units that run the guard, rendered for this machine; written to `to` (a directory, e.g. `/etc/systemd/system`) when given.                                                                                                                                                        |
| [`later`](#crowsnest.tools.later)(session[, preset, until, plan, ...])         | Put `session`'s item off until a preset time, or until it changes, whichever first.                                                                                                                                                                                                           |
| [`lineage`](#crowsnest.tools.lineage)(\*[, home, all_homes, config, ...])        | Who started whom: the live sessions as a forest of `parent -> child` edges.                                                                                                                                                                                                                   |
| [`live`](#crowsnest.tools.live)(\*[, home, all_homes, config, activity, ...]) | What every live session is doing now, as the page's `live/roster` document.                                                                                                                                                                                                                   |
| [`log`](#crowsnest.tools.log)(\*[, since, sessions, events, limit, ...])     | The event log's records, oldest first: `{"path", "files", "records"}`.                                                                                                                                                                                                                        |
| [`note`](#crowsnest.tools.note)(session, text, \*[, home, all_homes, ...])    | Set the note on `session`'s item; empty text removes it.                                                                                                                                                                                                                                      |
| [`publish`](#crowsnest.tools.publish)(\*[, to, command, publisher, ...])         | Render the report as a whole page and deliver it where its owner reads it.                                                                                                                                                                                                                    |
| [`reap`](#crowsnest.tools.reap)(\*[, apply, home, config, why, peek, ...])    | Which sessions the reaper would close, and why every other one is kept.                                                                                                                                                                                                                       |
| [`recap`](#crowsnest.tools.recap)(session, \*[, home, all_homes, config, ...]) | Five lines about one live session, read from disk: the answer to a `recap` intent.                                                                                                                                                                                                            |
| [`repo_url`](#crowsnest.tools.repo_url)(cwd)                                      | The browser URL of the repository at `cwd`'s `origin`, or `''`.                                                                                                                                                                                                                               |
| [`report`](#crowsnest.tools.report)(\*[, home, all_homes, config, ...])         | The roster as one self-contained HTML page: [`crowsnest.report.render_report()`](crowsnest.report.html.md#crowsnest.report.render_report) over what [`roster()`](#crowsnest.tools.roster) returns.                                                     |
| [`resolve`](#crowsnest.tools.resolve)(session, \*[, home, all_homes, ...])       | The live session a human means by `session`.                                                                                                                                                                                                                                                  |
| [`revive`](#crowsnest.tools.revive)(name, \*, cwd[, prompt, model, ...])        | Make sure a session named `name` runs -- the one it was, when that is possible.                                                                                                                                                                                                               |
| [`revive_killed`](#crowsnest.tools.revive_killed)(\*[, home, config, statuses, ...])   | Resume every unfinished session a reboot killed, each on its own model and effort.                                                                                                                                                                                                            |
| [`roster`](#crowsnest.tools.roster)(\*[, home, all_homes, config, ...])         | Every live session, most urgent first, each with a clipped view of its activity.                                                                                                                                                                                                              |
| [`seen`](#crowsnest.tools.seen)(session, \*[, home, all_homes, config, ...])  | Mark `session`'s item seen at its current revision: it dims until it changes.                                                                                                                                                                                                                 |
| [`sessions`](#crowsnest.tools.sessions)(\*[, home, all_homes, config])            | The live sessions of one home, or of every configured home when `all_homes`.                                                                                                                                                                                                                  |
| [`show`](#crowsnest.tools.show)(session, \*[, home, all_homes, config, ...])  | One session in full: its registry record, its activity unclipped, and its links.                                                                                                                                                                                                              |
| [`tell`](#crowsnest.tools.tell)(session, text, \*[, busy_ok, sender, ...])    | Message a live session through its inbox socket, from any session or process.                                                                                                                                                                                                                 |
| [`told`](#crowsnest.tools.told)(session, \*[, home, all_homes, config, ...])  | What one session told the person in the last `hours`, newest first, and the asks among it ([`crowsnest.told`](crowsnest.told.html.md#module-crowsnest.told)): `{"session", "since", "log", "older"}`.                                                                    |
| [`triage`](#crowsnest.tools.triage)(\*[, home, all_homes, config, ...])         | Every live session grouped by what it needs: the three-line answer to "where are we".                                                                                                                                                                                                         |
| [`turns`](#crowsnest.tools.turns)(session, \*[, last, before, home, ...])      | The last `last` turns of a session, oldest first; `before=N` pages back from turn N.                                                                                                                                                                                                          |
| [`typed_by_session`](#crowsnest.tools.typed_by_session)(\*[, hours, config, ...])         | What the person typed in the last `hours` in every session, by session id ([`crowsnest.told.Typed`](crowsnest.told.html.md#crowsnest.told.Typed)), through the cache of [`crowsnest.questions`](crowsnest.questions.html.md#module-crowsnest.questions). |
| [`undo`](#crowsnest.tools.undo)(session, \*[, home, all_homes, config, ...])  | Restore `session`'s attention record to before its last change.                                                                                                                                                                                                                               |
| [`unseen`](#crowsnest.tools.unseen)(session, \*[, home, all_homes, ...])        | Mark `session`'s item unread: it shows as new again.                                                                                                                                                                                                                                          |

### crowsnest.tools.attention_export(`*`, since=None, store=None)

Every attention record as its document, oldest change first; `since` (an ISO time
or date) keeps only those changed after it. The shape [`attention_import()`](#crowsnest.tools.attention_import) reads.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.tools.attention_import(docs, `*`, store=None)

Take attention documents into the store, last write winning by `updated_at`.

All are checked before any is written. Returns `{"written", "kept", "total"}`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.backfill_lineage(`*`, home=None, all_homes=False, config=None, lineage_path=None, events_path=None, ledger_dir=None, write=True)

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

### crowsnest.tools.brief(session, `*`, home=None, all_homes=False, config=None, digests_store=None)

openloops’ digest for one live session: what it has been doing, dated, in its words.

A digest is written by openloops when a session’s turn ends, so this answers “what has
this session been up to” without reading a transcript at all, and without spending a
turn of that session’s context. It is a lookup, not a second reader: the digest’s
content is openloops’ business, and `digests_store` is the seam it reads from.

`digest` is `None` when openloops has not digested this session yet – a normal
state for a session started minutes ago – and `why` says so.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.close(names, `*`, apply=True, archivable=False, home=None, config=None, with_children=False, peek=None, include_shell=False, all_homes=False, verified='')

Close the named sessions (whole name or id), each through the reaper’s checks.

`verified` (#644): the operator’s reason that the one named session is finished;
the unlanded check is skipped for it and the reason is logged with the close.

The home it looks in is [`reap()`](#crowsnest.tools.reap)’s (`scope` in the answer, #181): a session
closing by name sees its own home’s sessions unless `all_homes`.

`peek` (#381): the pane reader, as for [`reap()`](#crowsnest.tools.reap); the default closer’s re-read
uses it too.

`with_children=True` (#381) first closes their live children through the same checks
([`crowsnest.guard.close()`](crowsnest.guard.html.md#crowsnest.guard.close)); off by default.

Naming a session stands in for the reaper’s idle-age and ledger checks; a protected
session, one at work, a parent of a live session or one with unlanded work is kept.
`apply=False` only plans. `archivable=True` closes only sessions whose “can be
archived” claim still holds now. `include_shell=True` (#532) also closes a named
session running a command whose ledger says it is done. See [`crowsnest.guard.close()`](crowsnest.guard.html.md#crowsnest.guard.close).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.done(session, `*`, home=None, all_homes=False, config=None, row_context=None, store=None)

Mark `session`’s item handled: hidden until what it asks for changes.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.finished(`*`, idle_hours=None, home=None, config=None, progress=None, peek=None, all_homes=False)

Which sessions look finished (ledger says done), which to review (it says nothing)
and which ask the person something in their last message (kept), with the `crowsnest
close` line for the finished. Closes nothing.

The home it covers is [`reap()`](#crowsnest.tools.reap)’s (`scope` in the answer, #181).

`peek` (#381): the pane reader, as for [`reap()`](#crowsnest.tools.reap).

Each listed session’s `plan` row has `closeout`: what it may still have to do
([`crowsnest.closeout`](crowsnest.closeout.html.md#module-crowsnest.closeout), `[closeout]`), shown and never decided by.

See [`crowsnest.guard.finished()`](crowsnest.guard.html.md#crowsnest.guard.finished).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.guard_tick(`*`, home=None, config=None, nice=0, lock=None)

The OOM pass, then the reaper in the mode `[guard] reap` names (report by default).
`nice` lowers the resource check’s close pass that many steps (for good: only a
one-shot process should ask).

One tick at a time (#638): while another holds `lock` (default
`data_dir()/guard/tick.lock`), this one does nothing and answers `{"skipped":
why, "at": ...}`, so a slow tick under load is never joined by the next one.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.guard_units(`*`, to='', force=False, running=None)

The systemd units that run the guard, rendered for this machine; written to `to`
(a directory, e.g. `/etc/systemd/system`) when given.

When whenthen already runs the guard here (`crowsnest.guard.whenthen_guard_job()`,
or the `running` seam, `() -> "running" | "paused" | ""`), enabling the timer too
would make two runners, each pushing every alert (#552): `warnings` says so, and
writing (`to`) is refused unless `force`. A paused job only warns. Run as root through `sudo`, this reads root’s whenthen store, not the
user’s who ran `guard schedule`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.later(session, preset='', `*`, until=None, plan='', on_change=True, home=None, all_homes=False, config=None, row_context=None, store=None)

Put `session`’s item off until a preset time, or until it changes, whichever first.

`preset` is one of `crowsnest.attention.PRESETS` – `1h`, `evening`,
`tomorrow`, `change` – with the hours from the config file’s `[attention]`
table. `plan` is the optional one-line next step; `on_change=False` keeps it asleep
through changes, which `change` (no time at all) refuses.

`until` is an absolute wake time instead of a preset (an ISO 8601 time, or a
`datetime`; a naive one is local): for a caller that carries a tap made earlier, who
computes the time itself (#183). It is stored as given; one already past is due at
once. Give a preset or `until`, not both.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.lineage(`*`, home=None, all_homes=False, config=None, lineage_path=None, sources=None, extra_edges=(), sessions_read=None)

Who started whom: the live sessions as a forest of `parent -> child` edges.

[`crowsnest.lineage.graph()`](crowsnest.lineage.html.md#crowsnest.lineage.graph) over the same sessions [`roster()`](#crowsnest.tools.roster) reports, read
from the cheap sources only (the `spawn` lines crowsnest wrote, and what the process
table still shows). A fleet whose dispatcher has exited keeps its shape: the parent
comes back as a node with `alive` false, and its children are listed in `orphans`.

`sources` is [`crowsnest.lineage.graph()`](crowsnest.lineage.html.md#crowsnest.lineage.graph)’s seam, carried through to here so that
a surface can reach it without anything in this module changing – a reader for
another host’s sessions is added by passing it, not by editing this function.
`extra_edges` are edges to consider alongside whatever the sources find, which is
how [`backfill_lineage()`](#crowsnest.tools.backfill_lineage) shows a forest including what it has not written yet.

Run [`backfill_lineage()`](#crowsnest.tools.backfill_lineage) once on a machine that has been running sessions since
before crowsnest recorded parents, or this answers with the edges of today only.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.live(`*`, home=None, all_homes=False, config=None, activity=True, as_of=None)

What every live session is doing now, as the page’s `live/roster` document.

[`crowsnest.live.live_roster()`](crowsnest.live.html.md#crowsnest.live.live_roster): per session its `address`, `status`, `since`,
`waiting_for` and at most one call `in_flight`, plus `as_of`, every string
already through the page’s sanitiser. The courier writes it once per tick, and the page
paints a status chip per row from it (crowsnest#58).

Cheaper than [`roster()`](#crowsnest.tools.roster), because it runs every tick: no links, no ledgers, no
`git`, and a transcript tail is read only for a session that can have a call in
flight (waiting, busy, or in a shell). `activity=False` reads no tail at all, and
every `in_flight` is empty. `as_of` defaults to now, taken before the registry is
read, so the document never claims to be fresher than what it holds.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.log(`*`, since='1h', sessions=None, events=None, limit=None, events_path=None)

The event log’s records, oldest first: `{"path", "files", "records"}`.

`since` is a span back from now (`90m`, `2h`, `3d`) or an ISO time, `""` or
`None` for the whole log; `sessions` and `events` narrow it
([`crowsnest.eventlog.read()`](crowsnest.eventlog.html.md#crowsnest.eventlog.read)); `limit` keeps the newest that many.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.note(session, text, `*`, home=None, all_homes=False, config=None, row_context=None, store=None)

Set the note on `session`’s item; empty text removes it. Nothing reads a note as an
instruction.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.publish(`*`, to=None, command=None, publisher=None, relations_publisher=None, home=None, all_homes=False, config=None, tz=None, plain=False, row_context=None, page_path=None, console=None, refs=None, actions=None, owed=None, owed_check=None, blocked=None, questions=None, pages_root=None, logs_root=None, generation_budget=None)

Render the report as a whole page and deliver it where its owner reads it.

`generation_budget` is how many seconds the run may spend generating lines (actions,
gists, half pages, pairings; default `crowsnest.actions.DFLT_BUDGET_S`, `0` for
no bound): past it, the lines not yet made are skipped for this run, the page is
rendered without them and still delivered, and `result["generation_budget"]` says
how many were skipped (#221). A `claude` that cannot start is not tried again in the
run.

The destination is `to` (a local path, or `[user@]host:path` sent by rsync over
ssh) or `command` (argv with `{page}` for the rendered file); without either, the
config file’s `[publish]` table ([`crowsnest.config.publish_settings()`](crowsnest.config.html.md#crowsnest.config.publish_settings)).
`publisher` replaces the delivery: a callable `(page, to) -> str`
([`crowsnest.publish`](crowsnest.publish.html.md#module-crowsnest.publish)). The page is the static one with the open helper
(`open_helper=True` on [`report()`](#crowsnest.tools.report)), so run this on a schedule for a page that
stays fresh with nothing awake but the scheduler.

The relations page is sent beside it when `[relations]` says where (`to`, or a
`command` as above), or to `relations_publisher`, a callable of the same shape
given `[relations] to` (which may be empty). It is never handed to `publisher`:
one made for a single page would put it over the report.

`console` (default: the `[publish]` table’s `console`) is the base URL of a
console store the destination serves behind its owner’s login
([`crowsnest.report.ConsoleStore`](crowsnest.report.html.md#crowsnest.report.ConsoleStore)). Given one, the page is the interactive one,
and its buttons write there; `crowsnest courier` carries what they write, with no
LLM. `""` is the static page whatever the config file says.

`refs` (default: the `[publish]` table’s `refs`) first refreshes what the rows’
referenced issues and pull requests are now ([`report()`](#crowsnest.tools.report)’s `refs`), and
`actions` (default: the table’s `actions`) writes a few generated action lines
([`report()`](#crowsnest.tools.report)’s `actions`).

The rendered page is kept at `page_path` (default `<data dir>/publish/index.html`),
so the last one sent can be looked at locally.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.reap(`*`, apply=False, home=None, config=None, why='', peek=None, all_homes=False)

Which sessions the reaper would close, and why every other one is kept.

Without `home`, run by a session it covers that session’s own home, and
`all_homes` every local home; run from a shell or a timer, every local home
(`crowsnest.guard.sweep_home()`, #181). The answer’s `scope` says which.

`peek` (#381): the pane reader for the unsent-prompt check, `(session) -> pane text |
None`, default this machine’s tmux; another host’s pane reader goes here.

`apply=True` closes them (at most `[guard] max_closes`), each re-verified first,
with SIGTERM; the default only reports. `why` names what started the run and is
logged with each close. See [`crowsnest.guard`](crowsnest.guard.html.md#module-crowsnest.guard) for the checks.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.recap(session, `*`, home=None, all_homes=False, config=None, digests_store=None, text_limit=None)

Five lines about one live session, read from disk: the answer to a `recap` intent.

[`crowsnest.live.recap_lines()`](crowsnest.live.html.md#crowsnest.live.recap_lines) over its registry record, the tail of its transcript
and openloops’ digest (`digests_store` is [`brief()`](#crowsnest.tools.brief)’s seam). It sends the session
nothing and costs it no turn, which is the difference from an `ask`. Every line is
already through the page’s sanitiser, because the watcher writes them into the page’s
`db`. Raises `KeyError` when no live session matches, as [`resolve()`](#crowsnest.tools.resolve) does.

`text_limit` is how long one line may be: the page’s
[`crowsnest.live.RECAP_TEXT_LIMIT`](crowsnest.live.html.md#crowsnest.live.RECAP_TEXT_LIMIT) by default (the `db` anyone with the page
can read); a reader the owner alone sees, such as the claude.ai connector, may ask for
more, and a clipped line still ends on a whole sentence.

Returns `{"session", "lines", "made_at"}`, `session` being its sanitised address.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.repo_url(cwd)

The browser URL of the repository at `cwd`’s `origin`, or `''`.

Read once per directory per process: a roster asks for forty directories, most of
them the same few repositories.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.tools.report(`*`, home=None, all_homes=False, config=None, made_at=None, title='crowsnest', fragment=False, interactive=False, links=True, lineage_path=None, triage=True, with_lineage=True, tz=None, stale_after=None, store=None, plain=False, row_context=None, open_helper=False, console=None, refs=False, ref_store=None, actions=False, action_store=None, synthesiser=None, owed=False, owed_path=None, owed_check=False, blocked=False, blocked_path=None, themes=None, questions=False, question_cache=None, questions_page=False, pages=False, pages_root=None)

The roster as one self-contained HTML page: [`crowsnest.report.render_report()`](crowsnest.report.html.md#crowsnest.report.render_report)
over what [`roster()`](#crowsnest.tools.roster) returns. `fragment` drops the document wrapper for a host
that supplies its own (the artifact publisher).

`tz` is the zone the rows’ times are shown in (an IANA name, a `tzinfo`, or
`None` for this machine’s). `stale_after` is the age, as a `timedelta`, past
which an item is called stale. By default it is the `[attention]` table’s
`stale_after` ([`crowsnest.config.attention_settings()`](crowsnest.config.html.md#crowsnest.config.attention_settings)), the same number that
table gives everything else, so there is no second setting for it. `interactive`
adds the console, whose Later sheet takes its hours and snooze limit from that same
table.

`store` is the person’s attention store ([`crowsnest.attention`](crowsnest.attention.html.md#module-crowsnest.attention); by default one
JSON file per item under the data directory), and the page applies it: seen rows dim
and sort below the rest of their register, rows put off fold into a collapsed *Later*
block, rows handled and unchanged since are left out and counted, and the title counts
what is new, changed or woke in *Needs you*. A store that holds no readable record
renders the page exactly as it was before attention existed. `plain` ignores the
store, for a copy to share.

`row_context` is how every row is built and hashed ([`crowsnest.rows.RowContext`](crowsnest.rows.html.md#crowsnest.rows.RowContext):
the ledger directory, link resolvers, triage readers and owner, and attention’s
`identity` and `material`). It must be the one the verbs and the watcher were
given, or every seen item reads as changed; by default all three read it from the
config file ([`crowsnest.rows.dflt_row_context()`](crowsnest.rows.html.md#crowsnest.rows.dflt_row_context)), so they agree unless told
otherwise.

`triage=False` ignores the store as well, because `render_report()` never applies
it to a page without verdicts: the verbs pin the revision of the *triaged* row
([`crowsnest.rows.RowContext.row()`](crowsnest.rows.html.md#crowsnest.rows.RowContext.row)), so there every seen item would read as changed.

`made_at` is the moment the snapshot claims to be from; it defaults to now, but a
caller that wants byte-stable output passes it explicitly – this is the one
crowsnest function that stamps a generation time. `all_homes` reads every
configured home, and each row’s `home` field (present when it does) shows up in
the page.

`triage` classifies every row ([`crowsnest.triage`](crowsnest.triage.html.md#module-crowsnest.triage); `verdicts` is that
module’s seam) and the page then organises itself by what each session *needs* –
“Needs you” and “Safe to close” – rather than by what status it happens to be in,
which is the question a person actually has. `triage=False` renders the older
status-organised page; so does calling [`crowsnest.report.render_report()`](crowsnest.report.html.md#crowsnest.report.render_report) on a
roster whose rows carry no verdict.

`open_helper=True` adds the page’s open helper ([`crowsnest.report.OPEN_SCRIPT`](crowsnest.report.html.md#crowsnest.report.OPEN_SCRIPT)):
each account’s sessions open in the browser the reader chose, and a session with no
link gets a button that copies its `crowsnest open` command. For a page someone opens
in a browser; [`publish()`](#crowsnest.tools.publish) turns it on.

`refs=True` first asks GitHub (the `gh` CLI, [`crowsnest.refstate.refresh()`](crowsnest.refstate.html.md#crowsnest.refstate.refresh)) what
the rows’ referenced issues and pull requests are now, a few repositories at a time and
only those not asked about lately. Either way the page shows what `ref_store` knows
(default [`crowsnest.refstate.dflt_store()`](crowsnest.refstate.html.md#crowsnest.refstate.dflt_store)): open references first with their
titles, closed ones muted; a page whose store knows nothing renders as before.

`actions=True` first writes a generated action line for a few Needs-you rows whose
stored line is for another revision ([`crowsnest.actions.refresh()`](crowsnest.actions.html.md#crowsnest.actions.refresh); `synthesiser`
is its seam, `claude -p` by default). Either way each Needs-you row leads with the
line `action_store` holds for its revision, labelled *generated*.
`owed_check=True` (`[publish] owed_check`) adds a *Check* button to each Owed row of
an interactive page (`crowsnest.report.CHECK_SOURCE`, #512). `owed=True` adds the *Owed* register: openloops’ open manual-task issues, read from
a cache (`owed_path`, [`crowsnest.owed`](crowsnest.owed.html.md#module-crowsnest.owed)) that this call refreshes when it is more
than ten minutes old, never running an issue’s verify command. `blocked=True` adds
*Free to proceed* the same way (`blocked_path`, [`crowsnest.blocked`](crowsnest.blocked.html.md#module-crowsnest.blocked)): each issue
that waits on another, `ready`, `waits` or `?`. Both reach GitHub when their
cache is stale, so both are off by default and the page says so; a failure to reach it
renders the register as unavailable, with its reason, never as empty.
`themes` is the board’s `[themes]` table; `None` reads the config file’s.
`questions_page=True` also draws the register alone, as `"questions_html"`
([`crowsnest.report.render_report()`](crowsnest.report.html.md#crowsnest.report.render_report)’s `only="questions"`; `None` otherwise).
`questions=True` adds *Your questions* (`questions()`), read from a per-file
cache (`question_cache`) that this call brings up to date.

`links=False` leaves the references off the page. They are still resolved: a
verdict reader may read them, and the verbs pin the row with them. To resolve
nothing, or to read other ledgers, give `row_context` `resolvers=()` or a
`ledger_dir`, and give the verbs and the watcher the same one. A `ledger_dir` is
also what lets a test of this function not read the ledgers of whoever runs it.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.resolve(session, `*`, home=None, all_homes=False, config=None, exact=False)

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

### crowsnest.tools.revive(name, `*`, cwd, prompt='', model=None, effort='', resume_within_hours=168.0, resume_prompt='You were restarted (your process had exited, probably killed). Anything you were watching died with it: re-arm your watchers, then carry on.', home=None, config=None, spawner=None, confirm=0.0, alive=None, trust=False)

Make sure a session named `name` runs – the one it was, when that is possible.

For a watchdog. Already live: nothing is done. Otherwise the last session that went by
the name ([`crowsnest.guard.last_session()`](crowsnest.guard.html.md#crowsnest.guard.last_session)), and that is not running under any
other name, is resumed in its own folder when its transcript changed within
`resume_within_hours`. That keeps its Remote Control link – a phone still open on
it reconnects instead of facing a dead link – and it is sent `resume_prompt`. With
nothing to resume, or a resume that never registers (its tmux session is then
closed), a fresh session starts in `cwd` with `prompt`; its new link is pushed to
`[guard] notify`. A restart is never refused by the memory gate: it replaces a
session, it does not add one.

A machine runs one session of a name. With `home`, a session of that name in
another of its accounts is not this one: nothing is started, and the answer is
`elsewhere` with `how` naming the account (#788).

`confirm` (seconds, `DFLT_CONFIRM_S` = off, at most `MAX_CONFIRM_S`)
watches a resumed pid that long (`alive`, default `resumed_alive()`): one that
exits is resumed once more, and one that exits again is `failed` with `how`,
nothing fresh started, so the link is kept for the next try (#347). `retried`
names the pid that exited first. `trust` accepts the folder’s trust dialog for
Claude Code, as `spawn --trust` does: a session that ran in a worktree under bypass
permissions never recorded it, and its resume is refused without it (#347).

Returns `{"action": "alive"|"resumed"|"fresh"|"failed"|"elsewhere", "name", "pid",
"session_id", "session_url", "same_link"}`, with `retried` for a resume that held
on its second try and `how` for a failure or an `elsewhere` (whose `pid` is 0
and `session_id` empty: they would be another account’s).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.revive_killed(`*`, home=None, config=None, statuses=('busy', 'waiting', 'shell'), dry_run=False, model=None, effort='', resume_prompt='You were restarted (your process had exited, probably killed). Anything you were watching died with it: re-arm your watchers, then carry on.', spawner=None, is_alive=None, armed=False, armed_of=None, confirm=0.0, alive=None, trust=False)

Resume every unfinished session a reboot killed, each on its own model and effort.

`{"before": [...], "started": [...], "failed": [...], "refused": [...],
"after": [...]}`: the list `killed_sessions()` gives, what each resume
started (with the model and effort passed and where they were read from), and the
list again afterwards. `dry_run` only lists. `model`/`effort` override every
session’s own, as on `crowsnest revive`. Sessions are resumed one at a time through
the spawn gate, so a machine that cannot hold them all stops at the cap: the rest are
`refused` and a second run takes them. `armed` (with `armed_of`) also takes an
idle session that died with a watcher armed (`killed_sessions()`). `confirm`
and `alive` watch each resumed pid, as [`revive()`](#crowsnest.tools.revive) does: a resume that does not
hold on its second try is `failed`, saying so. `trust` is passed to each resume,
as on [`revive()`](#crowsnest.tools.revive).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.roster(`*`, home=None, all_homes=False, config=None, activity=True, links=None, ledger_dir=None, resolvers=None, text_limit=240, archive=False, claims_store=None, background=None, memory=False, watches=False, scheduler=None, \_pages=None)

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

### crowsnest.tools.seen(session, `*`, home=None, all_homes=False, config=None, row_context=None, store=None)

Mark `session`’s item seen at its current revision: it dims until it changes.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.sessions(`*`, home=None, all_homes=False, config=None)

The live sessions of one home, or of every configured home when `all_homes`.

With `all_homes` each record carries the name of the home it came from, and a home
marked `remote` in the config is read with a freshness rule instead of a pid check.
Rows keep the roster order within each home; homes come in config order.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`LiveSession`](crowsnest.registry.html.md#crowsnest.registry.LiveSession)]

### crowsnest.tools.show(session, `*`, home=None, all_homes=False, config=None, recent=6, links=True, ledger_dir=None, resolvers=None)

One session in full: its registry record, its activity unclipped, and its links.

`links` resolves every reference the session wrote – in its ledger and in its own
words – into a URL, a bare `#17` included ([`crowsnest.links`](crowsnest.links.html.md#module-crowsnest.links)). Unlike the
roster’s, this list is not cut short: a person asking about one session wants all of
them.

`session` carries `session_url` (claude.ai, when the session runs with Remote
Control) and `open_command` (the terminal command that reaches it either way), as
every [`roster()`](#crowsnest.tools.roster) row does – the two things a page naming the session links it by.
`memory` is there only for a session on this machine that runs under a memory limit
([`crowsnest.memlimit.usage()`](crowsnest.memlimit.html.md#crowsnest.memlimit.usage)).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.tell(session, text, `*`, busy_ok=False, sender=None, home=None, all_homes=False, config=None, deliver=None, events_path=None, exact=False, expects_reply=False, mark='', source='', require_accept=False)

Message a live session through its inbox socket, from any session or process.

`session` is resolved as [`resolve()`](#crowsnest.tools.resolve) does with `exact`, always: a whole name,
`name@home` or id, never a prefix or a pid (a prefix is refused, naming the sessions
it begins; `exact` is kept for older callers and changes nothing). With no `home`
and no `all_homes`, a name the caller’s home does not have is looked up in every
configured home, and the answer’s `found_in` names the home it was found in (#602). A `waiting` session is refused, a
busy one unless `busy_ok`, and one with no inbox here always
([`crowsnest.switchboard.tell()`](crowsnest.switchboard.html.md#crowsnest.switchboard.tell), which also writes the `message` event line).
`deliver` is the transport seam, `(session, text) -> None`. `expects_reply` marks
the message as one the sender waits on an answer to (the relations graph’s `waits_on`).
The answer’s `held_likely` is true when the receiver’s home does not `accept` peer
messages, so it may hold this one for its person or let it expire unread;
`require_accept` refuses such a session instead (reason `not_accepting`, #618).
A session on another machine is refused as `elsewhere` before anything else, except
that a marked message’s own checks come first (#564), so a good mark to a far session
is `elsewhere` and is never kept. A `deliver` given here is trusted to reach the
session wherever it is, so no far check is made.

Who the message is from (#572): with `mark` and `source`, the owner mark the
source’s own writer made over `crowsnest.switchboard.direct_doc()` is checked
here (a mark that does not hold refuses the message, never sends it unmarked), kept,
and the message carries `MARKED_NOTE` and a line telling
the receiver to run `crowsnest mark-check`: the check that counts is the
receiver’s own (`mark_check()`), since any process here can write a note.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.told(session, `*`, home=None, all_homes=False, config=None, hours=48.0, said_elsewhere=None, lineage_path=None, cache_dir=None, ref_state=None, now=None)

What one session told the person in the last `hours`, newest first, and the asks
among it ([`crowsnest.told`](crowsnest.told.html.md#module-crowsnest.told)): `{"session", "since", "log", "older"}`.

An ask last made before the window is kept while it is `open`; `older` counts the
other ones that may still wait. `said_elsewhere` is what the person typed, by session
([`typed_by_session()`](#crowsnest.tools.typed_by_session), read here when it is not given; `{}` looks nowhere): an
answer to a lookout settles a worker’s ask. What issues have become is read from the
store ([`crowsnest.refstate.state_of()`](crowsnest.refstate.html.md#crowsnest.refstate.state_of)): nothing is fetched. The text is as the
session wrote it: a page sanitises it first.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.triage(`*`, home=None, all_homes=False, config=None, ledger_dir=None, verdicts=None, owner='', activity=True, landers=None)

Every live session grouped by what it needs: the three-line answer to “where are we”.

[`crowsnest.triage.classify()`](crowsnest.triage.html.md#crowsnest.triage.classify) over the same rows [`roster()`](#crowsnest.tools.roster) reports, with each
session’s ledger read for what it wrote down. `verdicts` is that module’s seam.

Four groups (see [`crowsnest.triage.GROUPS`](crowsnest.triage.html.md#crowsnest.triage.GROUPS)), and the one that makes it honest is
`unclassified`: a session that has not said where it stands is reported as not
having said, never guessed into `safe_to_close`. A wrong “safe to close” is the
expensive error – somebody closes a terminal on unfinished work and nothing tells
them.

`landers` (the CLI gives `stopped_landers()`) adds `landers`: the merge
landers that are switched on and that nothing ticks, whose changes wait on a person
though no session says so (#655), apart from those it could not find out about. What
goes wrong there is its `error`, and costs none of the rest. Without `landers`
nothing is asked and there is no such key.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.turns(session, `*`, last=5, before=None, home=None, all_homes=False, config=None)

The last `last` turns of a session, oldest first; `before=N` pages back from turn N.

Each turn’s `reply` is its last text, whole; `texts` is every text of the turn, in
order, a long one cut to its start (`TURN_TEXT_CHARS`, less when there are many).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.typed_by_session(`*`, hours=48.0, config=None, lineage_path=None, cache_dir=None, now=None)

What the person typed in the last `hours` in every session, by session id
([`crowsnest.told.Typed`](crowsnest.told.html.md#crowsnest.told.Typed)), through the cache of [`crowsnest.questions`](crowsnest.questions.html.md#module-crowsnest.questions).

Read once, it serves [`told()`](#crowsnest.tools.told) for any number of sessions. The brief of a session
that crowsnest started is not the person’s words. Which sessions were started on
another machine is not known here, so no first prompt of a synced copy counts. A
prompt that the cache cut is left out: it may have gone on to say the opposite.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)]

### crowsnest.tools.undo(session, `*`, home=None, all_homes=False, config=None, row_context=None, store=None)

Restore `session`’s attention record to before its last change. One level deep;
raises `ValueError` when there is nothing to undo.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.tools.unseen(session, `*`, home=None, all_homes=False, config=None, row_context=None, store=None)

Mark `session`’s item unread: it shows as new again.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
