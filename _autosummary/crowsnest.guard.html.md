# crowsnest.guard

Keep a machine’s sessions inside its memory: a spawn gate, a reaper, and OOM tiers (#171).

On 2026-10-25/26 about 25 Claude Code sessions on a 7.6 GB server filled its RAM and its
swap, and the kernel OOM-killed sessions six times in two hours – the lookout among them.
Three mechanisms here, each answering one way that happened:

* **The gate** ([`gate()`](#crowsnest.guard.gate)), which `crowsnest.spawn.spawn()` calls before it starts
  anything: a spawn is refused ([`SpawnRefused`](#crowsnest.guard.SpawnRefused)) when the machine already runs
  [`session_cap()`](#crowsnest.guard.session_cap) sessions, or when one more would leave `MemAvailable` below the
  > configured floor. A name in `[guard] protect` – the lookout – is never refused, so a
  > watchdog restarting it always gets through. Refused, not queued: the caller (a lookout)
  > retries when it next wakes, and that is the queue.
* **The reaper** ([`plan()`](#crowsnest.guard.plan), [`reap()`](#crowsnest.guard.reap)), which closes a session only when every
  check in [`DFLT_CHECKS`](#crowsnest.guard.DFLT_CHECKS) passes: not protected, idle (never busy, waiting or running
  a shell), idle for `idle_hours`, its ledger saying it is done (triage’s
  `safe_to_close`, which never guesses), and **no unlanded work** in any repository it
  touched ([`unlanded()`](#crowsnest.guard.unlanded)). A check that raises keeps the session – the opposite of
  triage’s swallow-and-decline, because here the expensive error is closing live work.
  Dry run unless told otherwise; each close is re-verified first and is a SIGTERM, never a
  SIGKILL, and is logged with the `claude --resume` line that brings the session back.
  A person closes by name with [`close()`](#crowsnest.guard.close) (#193), where naming a session stands in for
  the idle-age and ledger checks and nothing else; [`finished()`](#crowsnest.guard.finished) proposes the names,
  splitting what passes into finished (the ledger says done) and for review (it says
  nothing), and closes nothing. A session that says it is done can be archived
  ([`archive_state()`](#crowsnest.guard.archive_state), #303) when the closing checks agree: its claim stands in for
  the idle age, as naming does, and [`finished()`](#crowsnest.guard.finished) lists those first.
* **OOM tiers** ([`oom_pass()`](#crowsnest.guard.oom_pass)): every registered session’s process tree gets an
  `oom_score_adj` by what it is doing, so that when memory runs out anyway the kernel
  takes an idle worker first and the lookout last.

[`tick()`](#crowsnest.guard.tick) runs the OOM pass and then the reaper in the mode `[guard] reap` names; a
systemd timer ([`units()`](#crowsnest.guard.units)) runs it every few minutes. Nothing here prints or exits.

Where there is no `/proc` (macOS), the OOM pass is a no-op, and the memory test and the
derived cap read [`memory_now()`](#crowsnest.guard.memory_now): `ps.memory` (the `memory` extra) gives the total and
the free percentage. Without the extra the cap applies only when `max_sessions` is set.

```pycon
>>> meminfo('/nonexistent/meminfo')
{}
>>> session_cap(GuardSettings(), {})
>>> session_cap(GuardSettings(), {'MemTotal': 7_751 * 1024 * 1024})  # tw
12
```

### Module Attributes

| [`DFLT_CHECKS`](#crowsnest.guard.DFLT_CHECKS)    | The reaper's checks, cheap first.                                                                                                                                                                             |
|-----------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`NAMED_CHECKS`](#crowsnest.guard.NAMED_CHECKS)   | The checks on a session a person closes by name.                                                                                                                                                              |
| [`SELECT_CHECKS`](#crowsnest.guard.SELECT_CHECKS)  | the reaper's, less the ledger gate.                                                                                                                                                                           |
| [`ARCHIVE_CHECKS`](#crowsnest.guard.ARCHIVE_CHECKS) | the named-close checks (naming stands in for the idle age and the ledger, and so does the claim), with the claim itself and a short quiet period added before the expensive unlanded check, which stays last. |

### Functions

| [`archivable`](#crowsnest.guard.archivable)(sessions, \*, ctx[, checks])            | [`archive_state()`](#crowsnest.guard.archive_state) of every session in `sessions` that made a claim, by id.                                                                                                                                                                                                                                                                                                                          |
|-----------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`archive_context`](#crowsnest.guard.archive_context)(\*, sessions[, settings, ...])     | A context for [`archive_state()`](#crowsnest.guard.archive_state) alone: no triage, which it does not read.                                                                                                                                                                                                                                                                                                                           |
| [`archive_state`](#crowsnest.guard.archive_state)(session, ctx, \*[, checks])          | Whether a session that said it can be archived can be; `None` when it never said.                                                                                                                                                                                                                                                                                                                                                                  |
| [`claude_alive`](#crowsnest.guard.claude_alive)(pid, \*[, proc])                      | Is `pid` a running `claude`? With `/proc`, its command line must say so.                                                                                                                                                                                                                                                                                                                                                                           |
| [`close`](#crowsnest.guard.close)(names, \*[, apply, home, config, ...])       | Close the sessions a person names, through the reaper's own checks and closer.                                                                                                                                                                                                                                                                                                                                                                     |
| [`finished`](#crowsnest.guard.finished)(\*[, idle_hours, home, config, ...])      | Propose what to close: the sessions that pass every check but the ledger's, sorted.                                                                                                                                                                                                                                                                                                                                                                |
| [`gate`](#crowsnest.guard.gate)(name, \*[, home, config, settings, mem, ...]) | Refuse a spawn of `name` when the machine is full; else say what was measured.                                                                                                                                                                                                                                                                                                                                                                     |
| [`last_session`](#crowsnest.guard.last_session)(name, \*[, home, names])              | The most recent session that went by `name`: `{session_id, cwd, transcript, active_at, bridge_session_id}`, or `None`.                                                                                                                                                                                                                                                                                                                             |
| [`last_words`](#crowsnest.guard.last_words)(session)                                | The opening and the end of the session's last reply, on one line; `""` if none.                                                                                                                                                                                                                                                                                                                                                                    |
| [`meminfo`](#crowsnest.guard.meminfo)([path])                                    | `/proc/meminfo` in bytes, `{}` where there is none (macOS, a test's path).                                                                                                                                                                                                                                                                                                                                                                         |
| [`memory_now`](#crowsnest.guard.memory_now)(\*[, path, read])                       | This machine's memory in the [`meminfo()`](#crowsnest.guard.meminfo) shape: `MemTotal` and `MemAvailable`.                                                                                                                                                                                                                                                                                                                      |
| [`notify`](#crowsnest.guard.notify)(url, title, body, \*[, timeout, ...])       | Push `body` to the person's ntfy topic URL through a `notices` channel (#335); `False` (never an exception) when it fails.                                                                                                                                                                                                                                                                                                                         |
| [`oom_pass`](#crowsnest.guard.oom_pass)(\*[, home, config, settings, ...])        | Write each registered session's tier into its process and every descendant.                                                                                                                                                                                                                                                                                                                                                                        |
| [`plan`](#crowsnest.guard.plan)(\*[, home, config, settings, sessions, ...])  | Every live session, each `{"session": row, "close": bool, "keep_because": [...]}`.                                                                                                                                                                                                                                                                                                                                                                 |
| [`reap`](#crowsnest.guard.reap)(\*[, apply, home, config, settings, ...])     | The plan, and -- only with `apply=True` -- the closes, at most `max_closes`.                                                                                                                                                                                                                                                                                                                                                                       |
| [`resume_line`](#crowsnest.guard.resume_line)(session, \*[, settings])               | The shell line that brings a closed session back, in its own account and on its own model.                                                                                                                                                                                                                                                                                                                                                         |
| [`scoped_home`](#crowsnest.guard.scoped_home)(home, \*[, config])                    | The one home `home` names, or `None` for "this machine's homes".                                                                                                                                                                                                                                                                                                                                                                                   |
| [`session_cap`](#crowsnest.guard.session_cap)(settings, mem)                         | How many sessions this machine may run: `max_sessions`, else derived from memory.                                                                                                                                                                                                                                                                                                                                                                  |
| [`tick`](#crowsnest.guard.tick)(\*[, home, config, settings, nice, ...])      | What the timer runs: the OOM pass, the count of sessions that vanished since the last tick ([`crowsnest.vanished`](crowsnest.vanished.html.md#module-crowsnest.vanished), #646), the reaper in `[guard] reap`'s mode, then the memory-pressure proposal when `[guard] pressure_below_percent` is set ([`crowsnest.pressure`](crowsnest.pressure.html.md#module-crowsnest.pressure)), from the reaper's own plan. |
| [`tier_of`](#crowsnest.guard.tier_of)(session, settings)                         | The `oom_score_adj` a session's processes get, by what it is doing.                                                                                                                                                                                                                                                                                                                                                                                |
| [`units`](#crowsnest.guard.units)(\*[, python, home, path])                    | The systemd units that run [`tick()`](#crowsnest.guard.tick), rendered for this machine.                                                                                                                                                                                                                                                                                                                                     |
| [`unlanded`](#crowsnest.guard.unlanded)(dirs, \*, since[, is_landed])             | Why work in these directories is not landed; `[]` when all of it is.                                                                                                                                                                                                                                                                                                                                                                               |

### Classes

| [`ReapContext`](#crowsnest.guard.ReapContext)(settings[, now, verdicts, ...])   | What every check reads, gathered once per run.   |
|------------------------------------------------------------------------------------------------|--------------------------------------------------|

### Exceptions

| [`SpawnRefused`](#crowsnest.guard.SpawnRefused)   | The machine is at its session cap or memory floor, or serves apps and the session gave no reason to run there; the spawn was not started.   |
|-----------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------|

### crowsnest.guard.ARCHIVE_CHECKS *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[Callable](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[LiveSession](crowsnest.registry.html.md#crowsnest.registry.LiveSession), [ReapContext](#crowsnest.guard.ReapContext)], [str](https://docs.python.org/3/builtins/stdtypes.html#str) | [None](https://docs.python.org/3/builtins/constants.html#None)], ...]* *= (<function check_protected>, <function check_resting>, <function check_prompt_empty>, <function check_claimed>, <function check_quiet>, <function check_nothing_unlanded>)*

the named-close
checks (naming stands in for the idle age and the ledger, and so does the claim), with
the claim itself and a short quiet period added before the expensive unlanded check,
which stays last. A check added to the reaper reaches this tuple too.

* **Type:**
  The checks that verify a session’s “can be archived” claim (#303)

### crowsnest.guard.DFLT_CHECKS *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[Callable](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[LiveSession](crowsnest.registry.html.md#crowsnest.registry.LiveSession), [ReapContext](#crowsnest.guard.ReapContext)], [str](https://docs.python.org/3/builtins/stdtypes.html#str) | [None](https://docs.python.org/3/builtins/constants.html#None)], ...]* *= (<function check_protected>, <function check_resting>, <function check_idle_for>, <function check_ledger_done>, <function check_prompt_empty>, <function check_nothing_unlanded>)*

The reaper’s checks, cheap first. Each returns why the session is kept, or `None`.
`nothing_unlanded` runs git, so it runs only once every cheaper check has passed.

### crowsnest.guard.NAMED_CHECKS *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[Callable](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[LiveSession](crowsnest.registry.html.md#crowsnest.registry.LiveSession), [ReapContext](#crowsnest.guard.ReapContext)], [str](https://docs.python.org/3/builtins/stdtypes.html#str) | [None](https://docs.python.org/3/builtins/constants.html#None)], ...]* *= (<function check_protected>, <function check_resting>, <function check_prompt_empty>, <function check_nothing_unlanded>)*

The checks on a session a person closes by name. Naming it stands in for two of the
reaper’s checks – how long it has been idle, and whether its ledger says it is done
(most ledgers say nothing) – and for nothing else: a protected session, one at work,
the parent of a live session, or one with unlanded work is still kept.

### *class* crowsnest.guard.ReapContext(settings, now=time(), verdicts=dict(), ledger_verdicts=dict(), parents=frozenset({}), live=frozenset({}), settled=frozenset({}), live_error='', callers=frozenset({}), argv_of=<function ReapContext.<lambda>>, touched_cache=None, is_landed=None, prs=None, memo=dict(), claims=None, peek=<function ReapContext.<lambda>>, ledger_dir=None, derived=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What every check reads, gathered once per run.

`verdicts` maps a session id to its triage verdict (`group`, `said_at`);
`parents` holds the names and ids of sessions that spawned a live one, in any of
this machine’s homes (`_live_parents()`; `live` is those sessions’
`(label, id)` pairs, which `close --with-children` recomputes from as it closes;
`live_error` says why the other homes could not be read, and then every parent
an edge names is kept); `settled` the `(label, id)` of live sessions resting past
`idle_hours` (`_settled()`), which keep no parent: a child idle for a day
reports to nobody, and a parent of one stayed open as long as it did; `callers` the
session ids of whoever runs this; `is_landed` is [`unlanded()`](#crowsnest.guard.unlanded)’s (ancestry);
`prs(slug, branch)` lists a branch’s pull requests, by default
[`crowsnest.ownwork.gh_prs()`](crowsnest.ownwork.html.md#crowsnest.ownwork.gh_prs) (squash merges and stated holds, #198); `memo`
keeps git and pull-request answers for the run, so a shared checkout is asked once.
`claims` maps a session id to its “can be archived” claim ([`crowsnest.claims`](crowsnest.claims.html.md#module-crowsnest.claims));
`None` reads [`crowsnest.claims.dflt_store()`](crowsnest.claims.html.md#crowsnest.claims.dflt_store) when a check first needs it.
`peek(session)` is its tmux pane with escapes, `None` when it has none
([`crowsnest.prompt.dflt_peek()`](crowsnest.prompt.html.md#crowsnest.prompt.dflt_peek) in a reaper run; nothing to read by default).
`ledger_dir` is where the ledgers triage read live (`None`: the default folder);
a `state` written by hand is dated from the session’s own write to it (#583).
`ledger_verdicts` maps the id of a session running a command (`shell`) to the
verdict its ledger alone gives (`ledger_only_verdicts()`): triage’s own verdict
for it is the registry’s `working`, which outranks the ledger, so `close
--include-shell` reads this one instead (#532).
`derived` (#638, `None` by default) keeps answers read from a session’s
transcripts while those are unchanged (`derived_store()`): the claim’s own turn
for `check_claimed()`, and `check_nothing_unlanded()`’s verdict while its
checkouts are unchanged too, for at most `_reuse_window()`. Only what shows or
proposes passes one, the roster’s archive marks and [`crowsnest.tools.finished()`](crowsnest.tools.html.md#crowsnest.tools.finished),
since `close` checks each session again: the reaper and `close` always read afresh.

### crowsnest.guard.SELECT_CHECKS *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[Callable](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[LiveSession](crowsnest.registry.html.md#crowsnest.registry.LiveSession), [ReapContext](#crowsnest.guard.ReapContext)], [str](https://docs.python.org/3/builtins/stdtypes.html#str) | [None](https://docs.python.org/3/builtins/constants.html#None)], ...]* *= (<function check_protected>, <function check_resting>, <function check_idle_for>, <function check_prompt_empty>, <function check_nothing_unlanded>)*

the reaper’s, less the ledger gate. [`finished()`](#crowsnest.guard.finished) reads the
ledger itself, to sort what passes into *finished* and *for review*. Both tuples are
the reaper’s by exclusion, so a check added there reaches them too.

* **Type:**
  The selector’s checks

### *exception* crowsnest.guard.SpawnRefused

Bases: [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

The machine is at its session cap or memory floor, or serves apps and the session
gave no reason to run there; the spawn was not started.

### crowsnest.guard.archivable(sessions, \*, ctx, checks=(<function check_protected>, <function check_resting>, <function check_prompt_empty>, <function check_claimed>, <function check_quiet>, <function check_nothing_unlanded>))

[`archive_state()`](#crowsnest.guard.archive_state) of every session in `sessions` that made a claim, by id.

Only claims are verified, so git runs for those few sessions alone, several at a time
and each for a bounded time, as [`plan()`](#crowsnest.guard.plan) checks them (`_reasons_each()`): the
longer one of a named session, since a check cut short leaves nothing for the next run.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.guard.archive_context(`*`, sessions, settings=None, config=None, derived=None)

A context for [`archive_state()`](#crowsnest.guard.archive_state) alone: no triage, which it does not read.

`sessions` should be every session the caller can see, other machines’ included,
so that a parent of a live session anywhere is known as one. `derived` is
`ReapContext.derived` (#638): the roster passes `derived_store()`.

* **Return type:**
  [`ReapContext`](#crowsnest.guard.ReapContext)

### crowsnest.guard.archive_state(session, ctx, \*, checks=(<function check_protected>, <function check_resting>, <function check_prompt_empty>, <function check_claimed>, <function check_quiet>, <function check_nothing_unlanded>))

Whether a session that said it can be archived can be; `None` when it never said.

The signal is `crowsnest archivable "<evidence>"` run inside the session
([`crowsnest.claims`](crowsnest.claims.html.md#module-crowsnest.claims)). Saying it is not enough: `checks`
([`ARCHIVE_CHECKS`](#crowsnest.guard.ARCHIVE_CHECKS)) must find nothing to keep, so a session with unlanded work
of its own is never archivable, whatever it said. Returns
`{"archivable": bool, "why": str}`; `why` is what keeps it.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.guard.claude_alive(pid, `*`, proc=None)

Is `pid` a running `claude`? With `/proc`, its command line must say so.

A registry file outlives a session that was OOM-killed, and its pid is reused; signal
0 alone would count that stranger as the session. Without `/proc` this is
[`crowsnest.registry.pid_alive()`](crowsnest.registry.html.md#crowsnest.registry.pid_alive).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.guard.close(names, `*`, apply=True, home=None, config=None, settings=None, sessions=None, ctx=None, checks=None, archivable=False, closer=None, log_path=None, recent_store=None, with_children=False, edges=None, peek=None, include_shell=False, verified='')

Close the sessions a person names, through the reaper’s own checks and closer.

`verified` (#644, off when empty) is the operator’s word that one named session is
finished, with why: it closes through `VERIFIED_CHECKS`, which skip the
unlanded check as naming already skips the idle and ledger ones, and logs
`why: "verified: <reason>"` with the resume line. Exactly one name, never with
`archivable`, `with_children` or `checks`: an override covers what a person
read, one session at a time.

`include_shell=True` (#532, off by default) also closes a named session that is
running a command of its own (`shell`), only when its ledger says it is done
(`check_resting_or_done_shell()`): a finished session left with a long command
(a watch, a server) otherwise stays open for days. Its command ends with it. Every
other check still keeps, and the closer’s re-read accepts `shell` too.

`peek` (#381) is the pane reader for the unsent-prompt check and for the default
closer’s re-read: `(session) -> pane text | None`, default this machine’s tmux.

`with_children=True` (#381, off by default) first closes the named sessions’ live
children, deepest first, each through the same checks and closer, and plans again
after each layer (a parent is kept while a child lives, so the parent can only close
once its children did). A child is found by the lineage’s `spawn` edges (`edges`,
default [`crowsnest.lineage.from_records()`](crowsnest.lineage.html.md#crowsnest.lineage.from_records)) and only by session id (an edge
that does not name its child’s id is skipped, never matched by name, since a new
session can take a gone child’s name), and its parent then stays kept. A child kept by a check stays, with its
reason in `plan`; nothing closes past a check. Each child closed is listed in
`children` and in `closed`.

`archivable=True` closes only those whose “can be archived” claim still holds now
([`ARCHIVE_CHECKS`](#crowsnest.guard.ARCHIVE_CHECKS), #303): the line [`finished()`](#crowsnest.guard.finished) proposes for them, which a
person may answer after the session was given new work. `checks` overrides both.

The person’s naming replaces the idle-age and ledger checks ([`NAMED_CHECKS`](#crowsnest.guard.NAMED_CHECKS));
every other check still keeps, but when few are named, with no other option, it may take
longer than in a reap (`NAMED_TIMEOUT_S`, `NAMED_GIT_TIMEOUT`, #791), each close is
`sigterm_closer()`’s (re-read, then SIGTERM), and each is logged with its resume
line like a reap’s. Not capped by `max_closes`: the person chose how many.
`apply=False` only plans.

Returns `{applied, would_close, closed, plan, unknown}`; `unknown` maps each name
that matched no single live session to why. Each plan row also carries `ledger`,
the triage group, for the person to see what they are overriding.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.guard.finished(\*, idle_hours=None, home=None, config=None, settings=None, sessions=None, ctx=None, checks=(<function check_protected>, <function check_resting>, <function check_idle_for>, <function check_prompt_empty>, <function check_nothing_unlanded>), claimed_checks=(<function check_protected>, <function check_resting>, <function check_prompt_empty>, <function check_claimed>, <function check_quiet>, <function check_nothing_unlanded>), words=<function last_words>, workers=8, timeout=120.0, progress=None, peek=None, derived=None, closeout=None)

Propose what to close: the sessions that pass every check but the ledger’s, sorted.

`peek` (#381) is the pane reader for the unsent-prompt check (default this machine’s
tmux); another host’s pane reader goes here.

The sessions are checked `workers` at a time, one whose checks outlast `timeout`
seconds is kept, and `progress(done, total)` reports each finished (#228).

`derived` (`derived_store()`, #808) reuses what unchanged transcripts and
checkouts gave a moment ago, as the roster’s marks do: this proposes, and `close`
checks each session again, afresh. `None` reads afresh here too, which a caller
that closes on this answer needs.

`closeout` ([`crowsnest.closeout.looker()`](crowsnest.closeout.html.md#crowsnest.closeout.looker); default none) says what a listed
session may still have to do. It is asked once the sessions are sorted and its answer
is only shown, as `closeout` in the session’s `plan` row: no list and no command
here depends on it.

Closes nothing. A session that is resting, idle for `idle_hours` (default
`[guard] idle_hours`), not protected and with nothing unlanded is

* **finished** when its ledger says done, with an all-clear newer than its last
  prompt (checked even when `[guard] require_done` is off);
* **for review** when its ledger says nothing (`unclassified`) or its all-clear is
  stale. Its last words come with it, for a person to read and decide: triage never
  guesses, so a quiet ledger is never taken for a finished one;
* **kept** when its ledger says anything else (it needs the person, or is working),
  or its last message asks the person something (listed under `asking`, to be
  answered, and never proposed for closing).

**Archivable** (#303) are the sessions that said they can be archived
(`crowsnest archivable`, [`crowsnest.claims`](crowsnest.claims.html.md#module-crowsnest.claims)) and that `claimed_checks`
([`ARCHIVE_CHECKS`](#crowsnest.guard.ARCHIVE_CHECKS)) let through, however recently they stopped: the claim
stands in for the idle age. They are listed longest idle first, and no archivable
session is also listed for review.

`archivable`, `finished`, `review` and `asking` are session ids. `command` is the
`crowsnest close` line for the finished ones that are not archivable; `archive_command` is the `crowsnest
close --archivable` line for the archivable ones, which re-verifies each claim when
it runs, since the answer can come after the session was given new work. Both name
sessions by id, what a lookout proposes and the person answers yes to: by then a name
may belong to a new session that [`close()`](#crowsnest.guard.close) would close without the idle and
ledger checks. Every `plan` row carries `archivable` and `name`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.guard.gate(name, `*`, home=None, config=None, settings=None, mem=None, is_alive=None)

Refuse a spawn of `name` when the machine is full; else say what was measured.

Raises [`SpawnRefused`](#crowsnest.guard.SpawnRefused) when the live sessions already reach [`session_cap()`](#crowsnest.guard.session_cap),
or when `MemAvailable` minus one session’s `session_mb` would fall below
`min_available`. The message names the measure and the idle sessions that have been
resting longest, which are what a person (or `crowsnest reap`) would close first.
A name in `protect` passes always: the watchdog restarting the lookout must never be
the spawn that is turned away.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.guard.last_session(name, `*`, home=None, names=None)

The most recent session that went by `name`: `{session_id, cwd, transcript,
active_at, bridge_session_id}`, or `None`.

Candidates are every registry record under that name, live or left behind by a
process that died (an OOM kill leaves its file), and every session id the event and
lineage logs ever named so ([`crowsnest.lineage.names_by_session_id()`](crowsnest.lineage.html.md#crowsnest.lineage.names_by_session_id)). The one
whose transcript changed last wins.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.guard.last_words(session)

The opening and the end of the session’s last reply, on one line; `""` if none.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.guard.meminfo(path=None)

`/proc/meminfo` in bytes, `{}` where there is none (macOS, a test’s path).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`int`](https://docs.python.org/3/builtins/functions.html#int)]

### crowsnest.guard.memory_now(`*`, path=None, read=None)

This machine’s memory in the [`meminfo()`](#crowsnest.guard.meminfo) shape: `MemTotal` and `MemAvailable`.

`/proc/meminfo` where there is one; else [`crowsnest.pressure.reading()`](crowsnest.pressure.html.md#crowsnest.pressure.reading)
(`ps.memory`, the `memory` extra), which on a Mac knows the free percentage and
the total, so the gate and the cap work there too. `{}` when neither gives a figure.
The Mac’s percentage is `kern.memorystatus_level`: memory that is neither wired nor
held by the compressor, so it counts app memory macOS can compress as available and the
floor trips later than on Linux’s stricter `MemAvailable`.

```pycon
>>> memory_now(path='/nonexistent', read=lambda: {'total': 4_000_000_000, 'available_percent': 25.0})
{'MemTotal': 4000000000, 'MemAvailable': 1000000000}
>>> memory_now(path='/nonexistent', read=lambda: {'error': 'x'})
{}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`int`](https://docs.python.org/3/builtins/functions.html#int)]

### crowsnest.guard.notify(url, title, body, `*`, timeout=10.0, click='', priority='', actions='', channel_of=None)

Push `body` to the person’s ntfy topic URL through a `notices` channel (#335);
`False` (never an exception) when it fails.

`click` is the link a tap on the notification opens; `priority` an ntfy priority
name (`high` breaks through a quiet topic and, on iOS, is time-sensitive; unset is
the server’s default); `actions` ntfy’s `Actions` header (buttons, e.g. `view,
Open approval, https://..., clear=true`), read by `push_actions()`. Each push is
a notice of its own (a fresh id: ntfy replaces a message sent again under one id).
`channel_of(url)` makes the channel (default `ntfy_channel()`); a test passes a
`notices.channels.recording.RecordingChannel`. A URL the channel cannot
represent (a query, a sub-path: `plain_ntfy_url()`) is POSTed as before, with
`timeout`; the channel applies its own bound.

Under pytest, the default channel never sends, unless the test sets
`CROWSNEST_NOTIFY_ALLOW_UNDER_TEST=1` along with a faked transport.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.guard.oom_pass(`*`, home=None, config=None, settings=None, sessions=None, proc=None, cgroups='/sys/fs/cgroup')

Write each registered session’s tier into its process and every descendant.

A descendant that is itself a registered session keeps its own tier. What a session
under a memory limit started goes before the session itself (`_child_tier()`,
#731), since the limit’s own victim is chosen among them; one started between two
ticks holds its parent’s value until the next. Only registered
sessions are touched: an unregistered `claude -p` is left to whatever else manages
it. The one exception is a session’s `tmux` server holding a *negative* value –
inherited when the lookout’s tree started it, and passed to every pane opened after
– which is reset to `0`. A process that exits mid-pass is skipped. A no-op without
`/proc`. Returns `{"set": {pid: value}, "errors": [...]}`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.guard.plan(\*, home=None, config=None, settings=None, sessions=None, ctx=None, checks=(<function check_protected>, <function check_resting>, <function check_idle_for>, <function check_ledger_done>, <function check_prompt_empty>, <function check_nothing_unlanded>), is_alive=None, workers=8, timeout=120.0, git_timeout=20.0, again_timeout=None, progress=None, peek=None)

Every live session, each `{"session": row, "close": bool, "keep_because": [...]}`.

`peek` (#381) reads a session’s pane for the unsent-prompt check: `(session) -> pane
text | None`, default this machine’s tmux; another host’s pane reader goes here. It
replaces the context’s own when both are given.

`close` only when no check found a reason to keep it. `checks` is the seam; each is
`(session, ctx) -> reason | None`. The sessions are checked `workers` at a time,
and one whose checks outlast `timeout` seconds is kept (#228: with ~150 live
sessions the sequential walk took over twenty minutes); `git_timeout` bounds each
git command they run. `progress(done, total)` reports each one finished.

`again_timeout` (off by default) checks the ones that outlasted it once more, with
that many seconds each: on a loaded machine the long sessions run out of time beside
each other at every run, and were kept for good. One round of the workers, so it adds
at most that long; the ones past `PLAN_WORKERS` stay kept.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.guard.reap(\*, apply=False, home=None, config=None, settings=None, sessions=None, ctx=None, checks=(<function check_protected>, <function check_resting>, <function check_idle_for>, <function check_ledger_done>, <function check_prompt_empty>, <function check_nothing_unlanded>), closer=None, log_path=None, why='', recent_store=None, peek=None, again_timeout=None)

The plan, and – only with `apply=True` – the closes, at most `max_closes`.

`peek` is the pane reader of [`plan()`](#crowsnest.guard.plan), and the default closer’s re-read uses it
too (#381).

`why` names what started the run (a timer’s `nightly`, mem-guard’s `memory`);
it is recorded with each close.

`again_timeout` is [`plan()`](#crowsnest.guard.plan)’s: `crowsnest reap` passes
`NAMED_TIMEOUT_S`, but not in a run that memory running short started
(nothing closes before the second try is done), and the guard’s tick, which has
alerts to send, does not.

`closer` is the seam that ends a session (`sigterm_closer()` by default). Every
close appends `{name, session_id, cwd, resume, result}` to
`data_dir()/guard/reaped.jsonl` and is pushed to `[guard] notify`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.guard.resume_line(session, `*`, settings=None)

The shell line that brings a closed session back, in its own account and on its own model.

`claude --resume` looks only in the account home it runs under, and a terminal may
export any `CLAUDE_CONFIG_DIR`, so the home is always stated (the session’s
transcript lives under it): left out, the line answers “no conversation found” in a
terminal opened with another account. The model and effort it last ran on (read from
its transcript, `crowsnest.spawn.original_record()`; `settings` gives them
directly) are stated too, as `--model` and `--effort`: left out, a pasted line
would start on the account’s default.

```pycon
>>> s = LiveSession(pid=1, session_id='abc', name='w', cwd='/r/my repo',
...     kind='interactive', status='idle', waiting_for='', status_since=0.0,
...     started_at=0.0, remote_control=True, version='2',
...     transcript='/h/.claude-iq/projects/p/abc.jsonl')
>>> resume_line(s)
"cd '/r/my repo' && CLAUDE_CONFIG_DIR=/h/.claude-iq claude --remote-control -n w --resume abc"
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.guard.scoped_home(home, `*`, config=None)

The one home `home` names, or `None` for “this machine’s homes”.

`home` is a path, or the name of a `[[homes]]` entry (`iq`, `main`), which is
what a person types on the command line. A bare word no `[[homes]]` entry carries
is an error, never a relative directory that holds no sessions: `--home iq` once
read `./iq` and fell back to every home, so each home’s plan came out the same.

```pycon
>>> scoped_home(None) is None
True
>>> scoped_home('/x/y').as_posix()
'/x/y'
```

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.guard.session_cap(settings, mem)

How many sessions this machine may run: `max_sessions`, else derived from memory.

Derived: `(MemTotal - reserve - min_available) / session_mb`, floored – what is
left for sessions after everything else and the headroom a tool call’s spike needs.
`None` (no cap) when neither is known.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.guard.tick(`*`, home=None, config=None, settings=None, nice=0, double_runner_of=None)

What the timer runs: the OOM pass, the count of sessions that vanished since the
last tick ([`crowsnest.vanished`](crowsnest.vanished.html.md#module-crowsnest.vanished), #646), the reaper in `[guard] reap`’s mode, then
the memory-pressure proposal when `[guard] pressure_below_percent` is set
([`crowsnest.pressure`](crowsnest.pressure.html.md#module-crowsnest.pressure)), from the reaper’s own plan.

With `[guard] resources = true` the reaper and the pressure proposal give way to the
resource check ([`crowsnest.resources`](crowsnest.resources.html.md#module-crowsnest.resources), #381): load, memory, disk and the bin every
tick, one push per crossing, and the reaper only in its rare close pass.

`"report"` (the default) plans and closes nothing; `"apply"` closes; `"off"`
skips the reaper. The last result is kept at `data_dir()/guard/last.json`.

A second runner (systemd’s timer *and* whenthen’s job, #552) is noted as
`double_runner` and pushed once per spell (`double_runner()`, the seam
`double_runner_of`, which answers `(runner, why)`; a bare string names no runner,
so it is noted but never recorded or pushed, #594).

A part that raises does not stop the others: the OOM pass’s and the resource check’s
failure is that part’s `error`, and `failed()` names it.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.guard.tier_of(session, settings)

The `oom_score_adj` a session’s processes get, by what it is doing.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### crowsnest.guard.units(`*`, python='', home='', path='')

The systemd units that run [`tick()`](#crowsnest.guard.tick), rendered for this machine.

Rendered rather than shipped verbatim so a checkout’s own interpreter and `$HOME`
go in and nothing machine-specific lives in the repository; a `git pull` is still
the whole deploy, since the unit runs `python -m crowsnest` from the checkout.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.guard.unlanded(dirs, `*`, since, is_landed=None)

Why work in these directories is not landed; `[]` when all of it is.

For every git checkout the directories are in, over the worktrees they name plus any
other worktree of the repository that moved after `since` (a subagent’s
`.claude/worktrees/agent-*`):

* any change, untracked files included (ignored ones not);
* a merge, rebase, cherry-pick, revert or bisect in progress;
* a `HEAD` that is not landed (a detached session worktree included);
* any branch of the repository that is not landed, when it moved or was committed to
  after `since` – a branch older than the session is not its work;
* a stash pushed after `since`.

*Landed* is `is_landed(repo, rev)`, by default `on_default_branch()`: merged
into a remote’s default branch. Pushed is not landed, and a repository with no
remote has nothing landed. Raises when git cannot answer; the caller keeps the
session.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]
