# crowsnest.lander

The standing lander: one per repository, it batches the changes handed to it, validates
each batch once with mergeset, and squash-lands each change in mergeset’s order (#304).

In a repository where many sessions work in parallel lanes, each lane landing its own
change means each one merges the base back in, waits for a gate on its own, and lands
on a base that moved under it (in the pilot repository, half of all changes merged the
base back in and 40% merged before CI finished). A lander does that once for many:

Hand-off
: A session whose change is ready runs `crowsnest land` ([`hand_off()`](#crowsnest.lander.hand_off)). Its PR
  gets the [`LABEL`](#crowsnest.lander.LABEL) and one comment recording who handed it off, and the session
  stops there: it does not merge (the merge hook refuses it, [`crowsnest.dependsguard`](crowsnest.dependsguard.html.md#module-crowsnest.dependsguard)).

Tick
: On a cadence (a timer runs `crowsnest lander tick`), [`tick()`](#crowsnest.lander.tick) collects the
  open PRs carrying the label, sets aside drafts and changes whose `Depends-On`
  changes are not in yet, and takes up to `batch` of the rest, oldest first, stacks
  whole. One `mergeset.analyze()` validates them merged together onto the default
  branch: the base is checked first (unless its tree is the one the last batch gated,
  version bumps marked `[skip ci]` since then aside,
  with the same validator, less than [`BASE_TRUST_HOURS`](#crowsnest.lander.BASE_TRUST_HOURS) ago; i2mint/mergeset#68),
  and only a failure is searched, narrowed to the failing tests where the validator
  can (i2mint/mergeset#72).

Landing
: The best set mergeset verified lands one squash commit per stack tip (a lone change
  is its own tip), in mergeset’s order; a stack lands bottom-up, each of its changes
  squash-merged through the forge in turn (so every PR reads as merged to `gh` and
  to anything that waits on it, #649). Before the first merge every
  intermediate tree is computed with `git merge-tree` and the last must equal the
  gated tree; before each merge the default branch, the switch and the PRs are read
  again; after each merge the default branch must have moved by exactly that commit to
  exactly that tree. Anything else stops the landing there ([`land_in_order()`](#crowsnest.lander.land_in_order)).

Replies
: Each change gets one PR comment, `Landed` or `Sent back, because ...`, and the
  session that handed it off, when it is alive on this machine and takes messages, is
  told the same line. A change is sent back only when mergeset proved it bad (it does
  not merge, it fails alone on a base checked this tick, or it fails with changes
  that landed) or the forge refused to merge it; anything else stays queued. When the
  default branch moves under a run before anything lands, the batch is rebased onto it
  and gated once more ([`rebased_tree()`](#crowsnest.lander.rebased_tree), up to [`REBASES`](#crowsnest.lander.REBASES) times), and lands
  if that passes; otherwise each change gets one `Still queued` comment per head
  (no session is woken: there is nothing to do). After a landing on a moved base,
  nothing dropped is sent back that tick, since mergeset’s evidence was against the
  old base (#592). A reply is written down before its first step, as a merge is
  before it is asked for, and what the forge did not take, or a run did not get to, the
  next tick finishes, once (#848).

The switch, and the heartbeat
: Whether a repository lands through the lander is a variable on the repository
  itself ([`SWITCH_VARIABLE`](#crowsnest.lander.SWITCH_VARIABLE)), so every machine a session runs on reads the same
  answer: `crowsnest lander on|off owner/name`. Every tick also stamps
  [`HEARTBEAT_VARIABLE`](#crowsnest.lander.HEARTBEAT_VARIABLE), and stamps it again every [`BEAT_EVERY_S`](#crowsnest.lander.BEAT_EVERY_S) while it
  runs and a gate run has started or ended within [`quiet_limit_s()`](#crowsnest.lander.quiet_limit_s) (#569: a gate
  can outlast the stale window; a lander stuck in one step must not); a lander whose
  stamp is older than
  [`STALE_AFTER_HOURS`](#crowsnest.lander.STALE_AFTER_HOURS) is treated as absent ([`accepting()`](#crowsnest.lander.accepting)): `crowsnest land`
  says so, and the merge hook lets sessions merge again. This machine’s
  `[lander."owner/name"]` table says *how* (checkout, validation, batch size).

Status
: Every tick writes the repository’s queue status ([`crowsnest.queues`](crowsnest.queues.html.md#module-crowsnest.queues), #201;
  `validating` before the long run) and appends one line per batch to
  `runs.jsonl`: members, evaluations, what landed and what was sent back, which is
  what measures whether batching pays.

Seams, one keyword argument each: `forge=` (default [`GhForge`](#crowsnest.lander.GhForge), the `gh`
CLI), `analyze=` (default `mergeset.analyze()`), `validate=` (default built from
the settings with `mergeset.command_validation()`), `depends=` (default
`mergeset.depends.check_change()`), `tell=` (default `_tell_session()`),
`load=` (default the one-minute load average), `state_dir=` and `queues_dir=`.
`mergeset` is the `integrate` extra.

### Module Attributes

| [`SWITCH_VARIABLE`](#crowsnest.lander.SWITCH_VARIABLE)       | `on` lands through the lander.                                                                                                                                                                                                                    |
|------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`HEARTBEAT_VARIABLE`](#crowsnest.lander.HEARTBEAT_VARIABLE)    | The repository variable every tick stamps with the time it started.                                                                                                                                                                               |
| [`HOST_VARIABLE`](#crowsnest.lander.HOST_VARIABLE)         | one box carries a repository's lander at a time, and a tick refuses while another box's heartbeat is recent ([`elsewhere()`](#crowsnest.lander.elsewhere)).                                                                       |
| [`STALE_AFTER_HOURS`](#crowsnest.lander.STALE_AFTER_HOURS)     | A lander whose last tick is older than this is treated as absent.                                                                                                                                                                                 |
| [`BEAT_EVERY_S`](#crowsnest.lander.BEAT_EVERY_S)          | a gate can outrun [`STALE_AFTER_HOURS`](#crowsnest.lander.STALE_AFTER_HOURS), and a lander that looks absent mid-run lets sessions merge under it and halt the run.                                                                       |
| [`BASE_TRUST_HOURS`](#crowsnest.lander.BASE_TRUST_HOURS)      | How long a base tree gated by the last batch is trusted without checking it again.                                                                                                                                                                |
| [`NO_CHECK`](#crowsnest.lander.NO_CHECK)              | How a commit says that no check needs to run on it, as a release's version bump does.                                                                                                                                                             |
| [`MOST_UNCHECKED`](#crowsnest.lander.MOST_UNCHECKED)        | How many such commits may follow the gated one.                                                                                                                                                                                                   |
| [`RED_RECHECK_HOURS`](#crowsnest.lander.RED_RECHECK_HOURS)     | How long a red default branch, with no new change handed off, is left before it is checked again.                                                                                                                                                 |
| [`MACHINE_TRIES`](#crowsnest.lander.MACHINE_TRIES)         | How many ticks in a row a gate's failure may be put down to the machine (a full disk, #717) before it is read as any other failure: a test that itself prints `ENOSPC`, or a change that eats the memory, must not hold the queue for good.       |
| [`MACHINE_FAILURE_HOURS`](#crowsnest.lander.MACHINE_FAILURE_HOURS) | How long after the last one such a failure still counts towards [`MACHINE_TRIES`](#crowsnest.lander.MACHINE_TRIES).                                                                                                                   |
| [`LABEL`](#crowsnest.lander.LABEL)                 | The label that hands a change to the lander.                                                                                                                                                                                                      |
| [`SENDER`](#crowsnest.lander.SENDER)                | The sender a told session sees, and the prefix of every comment the lander writes.                                                                                                                                                                |
| [`HANDOFF_MARK`](#crowsnest.lander.HANDOFF_MARK)          | The hidden line a hand-off comment carries, read back by [`parse_handoff()`](#crowsnest.lander.parse_handoff).                                                                                                                        |
| [`CALL_TIMEOUT`](#crowsnest.lander.CALL_TIMEOUT)          | Seconds one `gh` or `git` call may take.                                                                                                                                                                                                          |
| [`LANDINGS`](#crowsnest.lander.LANDINGS)              | The landing strategies [`land_in_order()`](#crowsnest.lander.land_in_order) knows.                                                                                                                                                    |
| [`RISKS`](#crowsnest.lander.RISKS)                 | no change is singled out).                                                                                                                                                                                                                        |
| [`KEEP_BRANCHES`](#crowsnest.lander.KEEP_BRANCHES)         | Branch names never deleted after a landing, whatever a PR's head is called.                                                                                                                                                                       |
| [`HANDED_KEEP_DAYS`](#crowsnest.lander.HANDED_KEEP_DAYS)      | How long a repository this box handed a change to stays in `crowsnest queue` (#674).                                                                                                                                                              |
| [`GROUP_GRACE_S`](#crowsnest.lander.GROUP_GRACE_S)         | How long a timed-out group has between SIGTERM and SIGKILL.                                                                                                                                                                                       |
| [`PR_FIELDS`](#crowsnest.lander.PR_FIELDS)             | The PR fields the lander reads.                                                                                                                                                                                                                   |
| [`TICK_RUNNING`](#crowsnest.lander.TICK_RUNNING)          | its status carries its deadline then (#645).                                                                                                                                                                                                      |
| [`OVERRUN_GRACE_S`](#crowsnest.lander.OVERRUN_GRACE_S)       | How long a tick's processes have between SIGTERM and SIGKILL when its deadline stops them (#645): a test runner may want a moment to end its own workers.                                                                                         |
| [`RUN_GRACE_S`](#crowsnest.lander.RUN_GRACE_S)           | Past its own timeout, every attempt counted, how long a gate call may still run before the deadline watcher stops it (#645): its worktree set-up and tear-down.                                                                                   |
| [`WATCH_EVERY_S`](#crowsnest.lander.WATCH_EVERY_S)         | How often the deadline watcher looks (#645).                                                                                                                                                                                                      |
| [`LIST_TIMEOUT_S`](#crowsnest.lander.LIST_TIMEOUT_S)        | the watcher holds its lock through a stop, and a stop must end before the tick does.                                                                                                                                                              |
| [`CLAIM_SETTLE_S`](#crowsnest.lander.CLAIM_SETTLE_S)        | two boxes that read "nobody" in the same minute both claim, and the later write wins.                                                                                                                                                             |
| [`EARLY_AFTER`](#crowsnest.lander.EARLY_AFTER)           | How long a gate run must take, in ticks' intervals, for a passed part of a batch to land before the search ends (#722): with a quicker gate, the next tick is the slower way.                                                                     |
| [`SQUASH_RETRIES`](#crowsnest.lander.SQUASH_RETRIES)        | How many more times a stack's child the forge refused right after its parent's squash is tried, and how far apart (#649's review: GitHub answers 405 "Base branch was modified" for a moment after a merge moved it).                             |
| [`MERGE_TICKS`](#crowsnest.lander.MERGE_TICKS)           | How many ticks in a row a change's merge may go without an answer from the forge before the change is sent back, so the ones behind it land.                                                                                                      |
| [`UNREAD_DAYS`](#crowsnest.lander.UNREAD_DAYS)           | How long a merge that was never seen to finish is asked about, when every read of it fails, before it is forgotten.                                                                                                                               |
| [`STALE_LOCK_S`](#crowsnest.lander.STALE_LOCK_S)          | only the tick that holds the lander's lock works there, and it has not begun to yet.                                                                                                                                                              |
| [`REBASES`](#crowsnest.lander.REBASES)               | How many times one run rebases its validated batch onto a default branch that moved under it (a person's merge in the web UI, a tool that does not ask the hook) and runs the gate once more, before it leaves the batch to the next tick (#592). |
| [`CONFLICTS_NOW`](#crowsnest.lander.CONFLICTS_NOW)         | The reason [`rebased_tree()`](#crowsnest.lander.rebased_tree) gives when the batch conflicts with the moved base: the one case where the next tick will likely send a change back.                                                   |
| [`DEFERRED_KEEP_DAYS`](#crowsnest.lander.DEFERRED_KEEP_DAYS)    | How long a deferral already said on a PR is remembered, so the same head is not told again on every tick the machine stays loaded.                                                                                                                |

### Functions

| [`accepting`](#crowsnest.lander.accepting)(repo, \*[, forge, now])                  | `(True, '')` when `repo` lands through a lander that is ticking, else `(False, why)`: switched off, or no tick for [`STALE_AFTER_HOURS`](#crowsnest.lander.STALE_AFTER_HOURS).                                                                                                                                                |
|-----------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`box_name`](#crowsnest.lander.box_name)()                                         | This box's short name, as the guard names it.                                                                                                                                                                                                                                                                                         |
| [`checkout_problem`](#crowsnest.lander.checkout_problem)(checkout)                         | What stops `checkout` from serving a lander, or `''` (#635): it must exist, git must read it, and fetching `origin` must bring every branch, or a pull request's head is never seen (a single-branch clone fetches only its own).                                                                                                     |
| [`descendants`](#crowsnest.lander.descendants)([pid, ps, timeout])                    | Every process below `pid` (default: this one), as `(pid, process group)`, from one `ps` listing; `None` when it cannot be read (not "none left").                                                                                                                                                                                     |
| [`edits_failing_test`](#crowsnest.lander.edits_failing_test)(outcome, others, \*, files_of)  | The first of `others` (ready changes outside the batch) that edits a file whose tests failed in `outcome`, and those files (#720): it may well be the fix, a flaky test's above all, and until it lands every batch pays for the failure.                                                                                             |
| [`elsewhere`](#crowsnest.lander.elsewhere)(forge, settings, \*, host, now)          | Why this box must not tick, or `''` (#635): the heartbeat is within [`other_box_window_s()`](#crowsnest.lander.other_box_window_s) and another box claimed the repository, or no box did (a crowsnest older than #635 ticks it), or this box's claim is older than the heartbeat (some writer that names no box ticked since). |
| [`end_groups`](#crowsnest.lander.end_groups)(pgids, \*[, grace])                     | End the process groups `pgids`: SIGTERM to all, then SIGKILL to those still there after `grace`.                                                                                                                                                                                                                                      |
| [`enrolled`](#crowsnest.lander.enrolled)(repo, \*[, forge])                        | Whether `repo`'s switch is on ([`SWITCH_VARIABLE`](#crowsnest.lander.SWITCH_VARIABLE)).                                                                                                                                                                                                                                     |
| [`expected_trees`](#crowsnest.lander.expected_trees)(checkout, base, heads)              | The tree after each `(id, head)` lands in turn as one squash commit.                                                                                                                                                                                                                                                                  |
| [`failed_together`](#crowsnest.lander.failed_together)(sets, \*, landed[, gone])          | What a search that ended early knows of the changes it left (#722): the smallest of `sets` (each `{change id: head}` that failed the gate) without what landed, and none that held a change sent back, which explains it.                                                                                                             |
| [`failure_line`](#crowsnest.lander.failure_line)(tail)                                 | The line of a validation's output that says what failed: the first that starts with `FAIL` (or a test runner's cross), else the last that is not a package manager's warning; `''` when there is none.                                                                                                                                |
| [`git`](#crowsnest.lander.git)(checkout, \*args)                              | `git -C checkout args`, stdout stripped; [`LanderError`](#crowsnest.lander.LanderError) on failure.                                                                                                                                                                                                                     |
| [`hand_off`](#crowsnest.lander.hand_off)(number, repo, \*[, forge, session, ...])  | Hand PR `number` of `repo` to the lander; `{"queued", "why", ...}`.                                                                                                                                                                                                                                                                   |
| [`handed_repos`](#crowsnest.lander.handed_repos)(\*[, path, now])                      | The repositories this box handed a change to within [`HANDED_KEEP_DAYS`](#crowsnest.lander.HANDED_KEEP_DAYS).                                                                                                                                                                                                                |
| [`handoff_comment`](#crowsnest.lander.handoff_comment)(\*, session, host, at)             | The comment a hand-off leaves: one line for people, one marker for the lander.                                                                                                                                                                                                                                                        |
| [`host_stamp`](#crowsnest.lander.host_stamp)(host, at)                               | The [`HOST_VARIABLE`](#crowsnest.lander.HOST_VARIABLE) value: the box, then the time it stamped the heartbeat with, so a heartbeat some other writer stamped is told apart.                                                                                                                                               |
| [`land_in_order`](#crowsnest.lander.land_in_order)(checkout, forge, \*, default, ...)   | Land `tips` one at a time onto `default`, each as one squash commit.                                                                                                                                                                                                                                                                  |
| [`landing_order`](#crowsnest.lander.landing_order)(merge, members, by_id)               | The ids to squash-merge, in turn: each of mergeset's `merge` tips, preceded by the members it is stacked on that no earlier entry lands, bottom of the stack first (#649).                                                                                                                                                            |
| [`located`](#crowsnest.lander.located)(repo, \*[, forge, host, now])              | Where `repo`'s lander runs, read off the repository rather than this box (#654).                                                                                                                                                                                                                                                      |
| [`merge_tree`](#crowsnest.lander.merge_tree)(checkout, ours, theirs)                 | The tree of merging `theirs` into `ours` (what a squash merge commits), or `None` when they conflict.                                                                                                                                                                                                                                 |
| [`other_box_window_s`](#crowsnest.lander.other_box_window_s)(settings)                       | How recent another box's heartbeat must be for a tick here to refuse: two of its intervals, and never less than three heartbeats of a running gate plus two forge calls, so one missed beat (a stamp that failed) never opens the door.                                                                                               |
| [`owner_of`](#crowsnest.lander.owner_of)(forge)                                    | The box that last claimed the repository, or `''`.                                                                                                                                                                                                                                                                                    |
| [`parse_handoff`](#crowsnest.lander.parse_handoff)(comments)                            | The last hand-off marker among `comments`: `{session, name, host, at}`, or `{}`.                                                                                                                                                                                                                                                      |
| [`pick_batch`](#crowsnest.lander.pick_batch)(ready, size, \*, default)               | Up to `size` changes, whole stacks only, the stack holding the oldest hand-off first.                                                                                                                                                                                                                                                 |
| [`queue_name`](#crowsnest.lander.queue_name)(repo)                                   | The repository's name in `crowsnest queue`.                                                                                                                                                                                                                                                                                           |
| [`quiet_limit_s`](#crowsnest.lander.quiet_limit_s)(settings)                            | How long a tick may go without starting or finishing a gate run and still beat: one run with every retry at `timeout_minutes`, plus one `interval_minutes`.                                                                                                                                                                           |
| [`rebased_tree`](#crowsnest.lander.rebased_tree)(checkout, \*, old, new, heads, ...)   | The tree of the batch `heads` rebased from `old` onto `new`, checked once by `validate`: `(tree, "")`, or `("", why)` when it cannot be landed this run.                                                                                                                                                                              |
| [`remember_hand_off`](#crowsnest.lander.remember_hand_off)(repo, \*[, path, now])           | Record that a session on this box handed a change to `repo`'s lander, so `crowsnest queue` lists that lander though it never ran here (#674).                                                                                                                                                                                         |
| [`run_deadline_s`](#crowsnest.lander.run_deadline_s)(settings)                           | The longest one gate call may run (#645): every attempt (`retries + 1`) of every stage (two with a `setup` command, each bounded by `timeout_minutes`), plus [`RUN_GRACE_S`](#crowsnest.lander.RUN_GRACE_S).                                                                                                            |
| [`run_in_group`](#crowsnest.lander.run_in_group)(argv, \*[, cwd, input, timeout, ...]) | `_run()`, with `argv` in a process group of its own: past `timeout` the whole group is ended (SIGTERM, then SIGKILL), helpers `gh` started included, and [`LanderError`](#crowsnest.lander.LanderError) says so.                                                                                                        |
| [`send_back`](#crowsnest.lander.send_back)(forge, change, why, \*, tell, repo)      | Take `change` out of the queue, and say why on the PR and to its session.                                                                                                                                                                                                                                                             |
| [`slug`](#crowsnest.lander.slug)(repo)                                         | A file-system name for `owner/name`.                                                                                                                                                                                                                                                                                                  |
| [`stacks_of`](#crowsnest.lander.stacks_of)(ready, \*, default)                      | `ready` grouped into stacks, parents first; a change based on a branch that is neither `default` nor a ready change's is left out (it waits for its parent).                                                                                                                                                                          |
| [`stop_descendants`](#crowsnest.lander.stop_descendants)(\*[, grace, listing])             | Stop every process below this one that leads or sits in a process group of its own (a gate run: mergeset starts each in its own session): SIGTERM to each such group, then SIGKILL to what is still listed after `grace`.                                                                                                             |
| [`switch`](#crowsnest.lander.switch)(repo, on, \*[, forge, tell])                | Turn `repo`'s lander on or off: one variable on the repository.                                                                                                                                                                                                                                                                       |
| [`tick`](#crowsnest.lander.tick)(repo, \*[, settings, forge, analyze, ...])    | One pass of the lander over `repo`: collect, validate one batch, land, reply.                                                                                                                                                                                                                                                         |
| [`tick_budget_s`](#crowsnest.lander.tick_budget_s)(settings)                            | How long one tick may keep starting gate runs: `tick_minutes`, else every evaluation it may spend at `timeout_minutes` each (`max_evaluations + 1` runs), so by default only the load defers a tick.                                                                                                                                  |
| [`tick_deadline_s`](#crowsnest.lander.tick_deadline_s)(settings)                          | The longest a tick may run by its settings (#645): its budget for starting gate runs ([`tick_budget_s()`](#crowsnest.lander.tick_budget_s)), plus one gate call at its limit ([`run_deadline_s()`](#crowsnest.lander.run_deadline_s): every stage and retry), plus one `interval_minutes`.                     |
| [`tooling_problem`](#crowsnest.lander.tooling_problem)(\*[, find_spec])                   | What the default analysis lacks, or `''`: mergeset must be importable where crowsnest runs (the `integrate` extra), or every tick fails on import (#635).                                                                                                                                                                             |
| [`tree_of`](#crowsnest.lander.tree_of)(checkout, ref)                             | The tree object id of `ref` in `checkout`.                                                                                                                                                                                                                                                                                            |
| [`unreadable_depends`](#crowsnest.lander.unreadable_depends)(body, \*, repo)                 | Why a `Depends-On` line of `body` cannot be read, or `''`.                                                                                                                                                                                                                                                                            |
| [`why_dropped`](#crowsnest.lander.why_dropped)(change_id, analysis, \*[, ...])        | Why mergeset kept `change_id` out, in one sentence, or `''` when it was not proven bad against what landed: then the change stays queued.                                                                                                                                                                                             |
| [`without_folders`](#crowsnest.lander.without_folders)(text, \*[, home])                  | `text` with each absolute path cut to its last part: a gate's own words are quoted on the pull request, and must not name this machine's folders there.                                                                                                                                                                               |
| [`without_known_failures`](#crowsnest.lander.without_known_failures)(batch, failed, \*, default) | `batch` without the second half of each set in `failed` it holds whole, at the same heads: that set would fail again, and its first half goes on with the search where the last tick left it.                                                                                                                                         |

### Classes

| [`DryForge`](#crowsnest.lander.DryForge)(forge, \*[, only])     | A forge that reads through `forge` and records every write instead of doing it.                                                                                                                                           |
|----------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`GhForge`](#crowsnest.lander.GhForge)(repo[, run])            | The forge through the `gh` CLI, for one repository `owner/name`.                                                                                                                                                          |
| [`Groups`](#crowsnest.lander.Groups)()                        | The process groups of calls still running, for a caller that returns before they are done and must end them itself (`crowsnest queue`, #664: a daemon thread is frozen at exit before its own timeout can end its child). |
| [`Queued`](#crowsnest.lander.Queued)(pr[, handoff, comments]) | One open PR carrying the label, with what the tick learned about it.                                                                                                                                                      |

### Exceptions

| [`GateDeferred`](#crowsnest.lander.GateDeferred)(why, waiting_on)   | A gate run the tick will not start: the machine is loaded or its disk full, or the tick's time is spent.                                                   |
|----------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`LanderError`](#crowsnest.lander.LanderError)                     | A forge or git call failed in a way the tick must not paper over; `exit_status` and `out` (its stdout) are the program's, when it ran to its end.          |
| [`Unanswered`](#crowsnest.lander.Unanswered)                      | A forge call that got no answer about what it asked: the network, a timeout, the forge's own trouble (5xx), or this machine's credentials (401, 403, 429). |
| [`Unreproducible`](#crowsnest.lander.Unreproducible)(change_id, why)  | Landing the tips one squash at a time would not give the validated tree; `change_id` is the change at which it goes wrong.                                 |

### crowsnest.lander.BASE_TRUST_HOURS *= 12.0*

How long a base tree gated by the last batch is trusted without checking it again.

### crowsnest.lander.BEAT_EVERY_S *= 900*

a
gate can outrun [`STALE_AFTER_HOURS`](#crowsnest.lander.STALE_AFTER_HOURS), and a lander that looks absent mid-run
lets sessions merge under it and halt the run. Well inside the stale window.

* **Type:**
  How often a lander restamps [`HEARTBEAT_VARIABLE`](#crowsnest.lander.HEARTBEAT_VARIABLE) while it validates (#569)

### crowsnest.lander.CALL_TIMEOUT *= 60*

Seconds one `gh` or `git` call may take.

### crowsnest.lander.CLAIM_SETTLE_S *= 3.0*

two
boxes that read “nobody” in the same minute both claim, and the later write wins.

* **Type:**
  Seconds a tick waits after claiming a repository before reading the claim back

### crowsnest.lander.CONFLICTS_NOW *= 'it does not merge cleanly on the new default branch'*

The reason [`rebased_tree()`](#crowsnest.lander.rebased_tree) gives when the batch conflicts with the moved base:
the one case where the next tick will likely send a change back.

### crowsnest.lander.DEFERRED_KEEP_DAYS *= 7*

How long a deferral already said on a PR is remembered, so the same head is not told
again on every tick the machine stays loaded.

### *class* crowsnest.lander.DryForge(forge, `*`, only=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A forge that reads through `forge` and records every write instead of doing it.

`only`: these PR numbers stand for the queue, labelled or not, so a repository can
be measured before it is enrolled.

#### queued(label)

The pull requests in `only` if any, else the forge’s queue for `label`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.lander.EARLY_AFTER *= 1.0*

How long a gate run must take, in ticks’ intervals, for a passed part of a batch to
land before the search ends (#722): with a quicker gate, the next tick is the slower way.

### crowsnest.lander.GROUP_GRACE_S *= 1.0*

How long a timed-out group has between SIGTERM and SIGKILL.

### *exception* crowsnest.lander.GateDeferred(why, waiting_on)

Bases: [`Exception`](https://docs.python.org/3/builtins/exceptions.html#Exception)

A gate run the tick will not start: the machine is loaded or its disk full, or the
tick’s time is spent. The tick ends `waiting` before anything lands, and the batch is gated again
on a later tick.

### *class* crowsnest.lander.GhForge(repo, run=<function \_run>)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The forge through the `gh` CLI, for one repository `owner/name`.

Every write goes through the REST API (`gh api`), never `gh pr edit`, which can
exit 1 on the Projects (classic) deprecation and change nothing.

#### add_label(number, label)

Put the label on `number`, creating the label first if the repository has none of that name.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### children(branch)

The numbers of the open pull requests whose base is `branch`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`int`](https://docs.python.org/3/builtins/functions.html#int)]

#### close(number)

Close pull request `number` without merging.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### comment(number, body)

Comment `body` on `number`.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### comments(number)

The bodies of every comment on pull request `number`, oldest first.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

#### default_branch()

The name of the repository’s default branch.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### delete_branch(branch)

Delete the remote branch `branch`; one that is already gone is not an error.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### pr(number)

The pull request `number` as `gh` JSON.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

#### queued(label)

The open pull requests carrying `label`, as `gh` JSON (at most 200).

GitHub finds them in its search index, which may lag behind a close or a label
taken off a moment ago: what each one says of itself is what counts.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

#### remove_label(number, label)

Take the label off `number`; a label that is not there is not an error.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### retarget(number, base)

Change the base branch of pull request `number` to `base`.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### run(`*`, cwd=None, input=None)

stdout of `argv`; [`LanderError`](#crowsnest.lander.LanderError) with its stderr when it fails.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### set_variable(name, value)

Set the repository variable `name` to `value`.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### squash(number, `*`, head_sha, subject, body='')

Squash-merge `number` with the title `subject` and message `body`, only if its head is still `head_sha`.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### variable(name)

The value of the repository variable `name`; `""` if it is not set.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### variables()

Every repository variable, by name, in one call.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### *class* crowsnest.lander.Groups

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The process groups of calls still running, for a caller that returns before they
are done and must end them itself (`crowsnest queue`, #664: a daemon thread is
frozen at exit before its own timeout can end its child). Starting a call and
recording its group happen under one lock, and so does [`close()`](#crowsnest.lander.Groups.close), so a call is
either recorded before the close (and ended with the rest) or never started.

#### close()

Refuse every later start; the groups still running.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`int`](https://docs.python.org/3/builtins/functions.html#int)]

#### start(popen)

`popen()`, recorded; [`LanderError`](#crowsnest.lander.LanderError) once closed, without starting.

* **Return type:**
  [`Popen`](https://docs.python.org/3/library/subprocess.html#subprocess.Popen)

### crowsnest.lander.HANDED_KEEP_DAYS *= 30*

How long a repository this box handed a change to stays in `crowsnest queue` (#674).

### crowsnest.lander.HANDOFF_MARK *= '<!-- crowsnest-lander handoff'*

The hidden line a hand-off comment carries, read back by [`parse_handoff()`](#crowsnest.lander.parse_handoff).

### crowsnest.lander.HEARTBEAT_VARIABLE *= 'CROWSNEST_LANDER_TICK'*

The repository variable every tick stamps with the time it started.

### crowsnest.lander.HOST_VARIABLE *= 'CROWSNEST_LANDER_HOST'*

one box
carries a repository’s lander at a time, and a tick refuses while another box’s
heartbeat is recent ([`elsewhere()`](#crowsnest.lander.elsewhere)). Kept apart from the heartbeat so a reader of
the heartbeat alone (an older crowsnest) reads it as it always did.

* **Type:**
  The repository variable every tick stamps with the box it runs on (#635)

### crowsnest.lander.KEEP_BRANCHES *= frozenset({'dev', 'develop', 'main', 'master', 'trunk'})*

Branch names never deleted after a landing, whatever a PR’s head is called.

### crowsnest.lander.LABEL *= 'lander'*

The label that hands a change to the lander. A protocol between machines, so it is
not configurable per machine.

### crowsnest.lander.LANDINGS *= ('squash',)*

The landing strategies [`land_in_order()`](#crowsnest.lander.land_in_order) knows.

### crowsnest.lander.LIST_TIMEOUT_S *= 5.0*

the watcher holds its lock
through a stop, and a stop must end before the tick does.

* **Type:**
  How long the stop’s `ps` listing may take (#645)

### *exception* crowsnest.lander.LanderError

Bases: [`RuntimeError`](https://docs.python.org/3/builtins/exceptions.html#RuntimeError)

A forge or git call failed in a way the tick must not paper over;
`exit_status` and `out` (its stdout) are the program’s, when it ran to its end.

### crowsnest.lander.MACHINE_FAILURE_HOURS *= 24*

How long after the last one such a failure still counts towards [`MACHINE_TRIES`](#crowsnest.lander.MACHINE_TRIES).

### crowsnest.lander.MACHINE_TRIES *= 3*

How many ticks in a row a gate’s failure may be put down to the machine (a full disk,
#717) before it is read as any other failure: a test that itself prints `ENOSPC`, or a
change that eats the memory, must not hold the queue for good.

### crowsnest.lander.MERGE_TICKS *= 3*

How many ticks in a row a change’s merge may go without an answer from the forge
before the change is sent back, so the ones behind it land.

### crowsnest.lander.MOST_UNCHECKED *= 10*

How many such commits may follow the gated one.

### crowsnest.lander.NO_CHECK *= re.compile('\\\\[(?:skip ci|ci skip|no ci|skip actions|actions skip)\\\\]', re.IGNORECASE)*

How a commit says that no check needs to run on it, as a release’s version bump does.

### crowsnest.lander.OVERRUN_GRACE_S *= 10.0*

How long a tick’s processes have between SIGTERM and SIGKILL when its deadline stops
them (#645): a test runner may want a moment to end its own workers.

### crowsnest.lander.PR_FIELDS *= 'number,title,url,state,isDraft,headRefName,headRefOid,baseRefName,body,labels,isCrossRepository'*

The PR fields the lander reads.

### *class* crowsnest.lander.Queued(pr, handoff=dict(), comments=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One open PR carrying the label, with what the tick learned about it.

#### *property* base *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The base branch name.

#### *property* branch *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The head branch name.

#### comments *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

a reply given since is told from those.

* **Type:**
  What was said on it when it was read

#### *property* handed_at *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

When it was handed to the lander (the handoff’s `at`), or `""`.

#### *property* head *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The head commit id.

#### *property* id *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The number as `#N`.

#### *property* number *: [int](https://docs.python.org/3/builtins/functions.html#int)*

The pull request’s number.

#### *classmethod* read(forge, pr)

`pr` with its latest hand-off.

* **Return type:**
  [`Queued`](#crowsnest.lander.Queued)

#### *property* title *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The pull request’s title.

### crowsnest.lander.REBASES *= 2*

How many times one run rebases its validated batch onto a default branch that moved
under it (a person’s merge in the web UI, a tool that does not ask the hook) and runs
the gate once more, before it leaves the batch to the next tick (#592).

### crowsnest.lander.RED_RECHECK_HOURS *= 2.0*

How long a red default branch, with no new change handed off, is left before it is
checked again. Measured on the pilot: a red base costs about eight gate runs a tick
(the base, the batch, each change alone, each run twice), so repeating it every tick
while nothing changed spends a night of machine time to learn nothing.

### crowsnest.lander.RISKS *= ('', 'history')*

no change is singled out).

* **Type:**
  `risk` values a lander table may give (`""`

### crowsnest.lander.RUN_GRACE_S *= 300.0*

Past its own timeout, every attempt counted, how long a gate call may still run
before the deadline watcher stops it (#645): its worktree set-up and tear-down.
mergeset kills a run at `timeout_minutes` itself; this catches the run it could not.

### crowsnest.lander.SENDER *= 'crowsnest lander'*

The sender a told session sees, and the prefix of every comment the lander writes.

### crowsnest.lander.SQUASH_RETRIES *= 2*

How many more times a stack’s child the forge refused right after its parent’s
squash is tried, and how far apart (#649’s review: GitHub answers 405 “Base branch
was modified” for a moment after a merge moved it).

### crowsnest.lander.STALE_AFTER_HOURS *= 3.0*

A lander whose last tick is older than this is treated as absent.

### crowsnest.lander.STALE_LOCK_S *= 600*

only the
tick that holds the lander’s lock works there, and it has not begun to yet.

* **Type:**
  How old an `index.lock` in the gate’s checkout is before it is a dead git’s

### crowsnest.lander.SWITCH_VARIABLE *= 'CROWSNEST_LANDER'*

`on` lands through the lander.

* **Type:**
  The repository variable that is the switch

### crowsnest.lander.TICK_RUNNING *= ('validating',)*

its status carries its
deadline then (#645). Any other state is published as the tick ends.

* **Type:**
  The states a tick publishes while it is still running

### crowsnest.lander.UNREAD_DAYS *= 7*

How long a merge that was never seen to finish is asked about, when every read of it
fails, before it is forgotten.

### *exception* crowsnest.lander.Unanswered

Bases: [`LanderError`](#crowsnest.lander.LanderError)

A forge call that got no answer about what it asked: the network, a timeout, the
forge’s own trouble (5xx), or this machine’s credentials (401, 403, 429). It says
nothing about a change, and its words are this machine’s, never a comment’s.

### *exception* crowsnest.lander.Unreproducible(change_id, why)

Bases: [`LanderError`](#crowsnest.lander.LanderError)

Landing the tips one squash at a time would not give the validated tree;
`change_id` is the change at which it goes wrong.

### crowsnest.lander.WATCH_EVERY_S *= 5.0*

How often the deadline watcher looks (#645). While a tick is over, it stops what runs
again at each look, so a retry started after a stop is stopped too.

### crowsnest.lander.accepting(repo, `*`, forge=None, now=None)

`(True, '')` when `repo` lands through a lander that is ticking, else
`(False, why)`: switched off, or no tick for [`STALE_AFTER_HOURS`](#crowsnest.lander.STALE_AFTER_HOURS).

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`bool`](https://docs.python.org/3/builtins/functions.html#bool), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.lander.box_name()

This box’s short name, as the guard names it.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.checkout_problem(checkout)

What stops `checkout` from serving a lander, or `''` (#635): it must exist, git
must read it, and fetching `origin` must bring every branch, or a pull request’s
head is never seen (a single-branch clone fetches only its own).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.descendants(pid=None, `*`, ps=None, timeout=5.0)

Every process below `pid` (default: this one), as `(pid, process group)`,
from one `ps` listing; `None` when it cannot be read (not “none left”). A process whose parent died
first was handed to init and is not found.

```pycon
>>> listing = "1 0 1\n10 1 10\n11 10 10\n12 11 12\n13 12 12\n14 1 14\n"
>>> descendants(10, ps=lambda: listing)
[(11, 10), (12, 12), (13, 12)]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`int`](https://docs.python.org/3/builtins/functions.html#int)]] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.lander.edits_failing_test(outcome, others, `*`, files_of)

The first of `others` (ready changes outside the batch) that edits a file whose
tests failed in `outcome`, and those files (#720): it may well be the fix, a flaky
test’s above all, and until it lands every batch pays for the failure.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Queued`](#crowsnest.lander.Queued), [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.lander.elsewhere(forge, settings, `*`, host, now)

Why this box must not tick, or `''` (#635): the heartbeat is within
[`other_box_window_s()`](#crowsnest.lander.other_box_window_s) and another box claimed the repository, or no box did
(a crowsnest older than #635 ticks it), or this box’s claim is older than the
heartbeat (some writer that names no box ticked since). A repository is claimed
afresh once its heartbeat is older than the window, so moving to a new crowsnest
costs one window at most.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.end_groups(pgids, `*`, grace=1.0)

End the process groups `pgids`: SIGTERM to all, then SIGKILL to those still
there after `grace`. Nothing where there are no process groups (Windows, where a
call left running at a deadline still outlives its caller).

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.lander.enrolled(repo, `*`, forge=None)

Whether `repo`’s switch is on ([`SWITCH_VARIABLE`](#crowsnest.lander.SWITCH_VARIABLE)).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.lander.expected_trees(checkout, base, heads)

The tree after each `(id, head)` lands in turn as one squash commit.

Raises [`Unreproducible`](#crowsnest.lander.Unreproducible) naming the change when one would conflict: then
the order does not reproduce on the forge, and nothing may land. A git call that
fails is a plain [`LanderError`](#crowsnest.lander.LanderError), which blames no change.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.lander.failed_together(sets, `*`, landed, gone=())

What a search that ended early knows of the changes it left (#722): the smallest
of `sets` (each `{change id: head}` that failed the gate) without what landed,
and none that held a change sent back, which explains it.

Only a hint for the next batch ([`without_known_failures()`](#crowsnest.lander.without_known_failures)), never a verdict:
the default branch has moved, and a flake or a change that mends another looks the
same here.

```pycon
>>> failed_together([{"a": "1", "b": "2", "c": "3"}, {"b": "2", "c": "3"}], landed=["a"])
[{'b': '2', 'c': '3'}]
>>> failed_together([{"a": "1", "b": "2"}], landed=["a"])
[]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### crowsnest.lander.failure_line(tail)

The line of a validation’s output that says what failed: the first that starts
with `FAIL` (or a test runner’s cross), else the last that is not a package
manager’s warning; `''` when there is none.

```pycon
>>> failure_line('PASS  a\nFAIL  test / Test (vitest)\nGATE FAIL\nnpm warn x')
'FAIL  test / Test (vitest)'
>>> failure_line('ok\nError: boom\nnpm warn deprecated y')
'Error: boom'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.git(checkout, \*args)

`git -C checkout args`, stdout stripped; [`LanderError`](#crowsnest.lander.LanderError) on failure.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.hand_off(number, repo, `*`, forge=None, session=None, host=None, now=None, tell=None)

Hand PR `number` of `repo` to the lander; `{"queued", "why", ...}`.

Refused (`queued` false, `why` says what to do instead) when the repository has
no lander ticking, the PR is not open, it is a draft, or a `Depends-On` line in its
description cannot be read ([`unreadable_depends()`](#crowsnest.lander.unreadable_depends), #675: the tick would only send
it back, hours later, with the same words). Handing off twice is harmless: the label
is already there and the marker is rewritten. A PR already in the queue whose line went
bad since is sent back ([`send_back()`](#crowsnest.lander.send_back): a comment on it, and `tell`, default
`_tell_session()`, to the session that handed it off, unless that is this one).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.lander.handed_repos(`*`, path=None, now=None)

The repositories this box handed a change to within [`HANDED_KEEP_DAYS`](#crowsnest.lander.HANDED_KEEP_DAYS).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.lander.handoff_comment(`*`, session, host, at)

The comment a hand-off leaves: one line for people, one marker for the lander.
`host` goes in as it is given ([`hand_off()`](#crowsnest.lander.hand_off) gives this machine’s mark).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.host_stamp(host, at)

The [`HOST_VARIABLE`](#crowsnest.lander.HOST_VARIABLE) value: the box, then the time it stamped the heartbeat
with, so a heartbeat some other writer stamped is told apart.

```pycon
>>> host_stamp('iqb', datetime(2026, 1, 2, tzinfo=timezone.utc))
'iqb 2026-01-02T00:00:00+00:00'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.land_in_order(checkout, forge, \*, default, base_sha, tips, gated_tree, landing='squash', still_ok=None, about_to=None, fetch=None, sleep=<built-in function sleep>)

Land `tips` one at a time onto `default`, each as one squash commit.

Every intermediate tree is computed first; the last must equal `gated_tree`.
Before each merge the default branch must still be the previous tip and
`still_ok(tip)` must say nothing; after it, the default branch must have moved by
exactly one commit to exactly the expected tree. Anything else stops there, and so
does a merge the forge refuses (its message is in `refused`, keyed by id).
`about_to(tip, base)` is called before the first write for each, so that the caller
can write down what a run that ends there leaves undone.

A stack’s child the forge refuses right after its parent landed in this run is
tried [`SQUASH_RETRIES`](#crowsnest.lander.SQUASH_RETRIES) more times, `SQUASH_RETRY_S` apart, and then
`held` (`{id: message}`), never `refused`: the forge may only be catching up
with the moved base, and the next tick lands it (#649). So is any change whose merge
the forge did not answer ([`Unanswered`](#crowsnest.lander.Unanswered)). After every refusal it reads
the default branch and the change again: one that is merged (by a timed-out try, or
one of an earlier run) counts as landed, and a base that moved otherwise, or cannot
be read, holds it at once.

Returns `{"landed": [(id, sha)], "halted": str, "refused": {id: message},
"unreproducible": id, "moved_to": sha, "unread": True}` (`unreproducible` only
when nothing was merged because the squash sequence would not give the validated
tree, `moved_to` only when it stopped because the default branch had moved there,
`unread` only when it or the change could not be read); it never raises
once a merge may have happened, so the caller always replies for what landed.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.lander.landing_order(merge, members, by_id)

The ids to squash-merge, in turn: each of mergeset’s `merge` tips, preceded by
the members it is stacked on that no earlier entry lands, bottom of the stack first
(#649). A member is never listed twice.

```pycon
>>> class Q:
...     def __init__(self, id, branch, base):
...         self.id, self.branch, self.base = id, branch, base
>>> ms = [Q("#1", "p", "main"), Q("#2", "c", "p"), Q("#3", "g", "c"), Q("#4", "x", "main")]
>>> landing_order(["#3", "#4"], ms, {m.id: m for m in ms})
['#1', '#2', '#3', '#4']
>>> landing_order(["#1", "#2"], ms, {m.id: m for m in ms})
['#1', '#2']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.lander.located(repo, `*`, forge=None, host=None, now=None)

Where `repo`’s lander runs, read off the repository rather than this box (#654).

`{"on", "host", "last_tick", "where"}`: the switch, the box that last claimed it
([`HOST_VARIABLE`](#crowsnest.lander.HOST_VARIABLE)), its heartbeat ([`HEARTBEAT_VARIABLE`](#crowsnest.lander.HEARTBEAT_VARIABLE)), and `where`:

* `unknown` – the variables were read and none of the three is set: a repository
  that was never switched to a lander (one the token cannot read raises instead);
* `off` – switched off;
* `absent` – no tick on any box for [`STALE_AFTER_HOURS`](#crowsnest.lander.STALE_AFTER_HOURS), as [`accepting()`](#crowsnest.lander.accepting)
  reads it;
* `here` – this box (`host`) holds the claim, and stamped the last heartbeat;
* `elsewhere` – another box ticks it, or a writer that names no box (a crowsnest
  older than #635) stamped the heartbeat after the claim, as [`elsewhere()`](#crowsnest.lander.elsewhere) reads it.

A status file on this box can outlive a lander that moved or a tick that was killed;
the repository’s variables cannot. One read of the forge when it has `variables()`
([`GhForge`](#crowsnest.lander.GhForge)), else one per variable.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.lander.merge_tree(checkout, ours, theirs)

The tree of merging `theirs` into `ours` (what a squash merge commits), or
`None` when they conflict. No checkout, no working tree.

Only exit status 1 with a tree printed is git’s word for a conflict (a missing
object gives 1 too, and no tree). Any other failure, a timeout or a kill, says
nothing about the changes, and is raised.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.lander.other_box_window_s(settings)

How recent another box’s heartbeat must be for a tick here to refuse: two of its
intervals, and never less than three heartbeats of a running gate plus two forge
calls, so one missed beat (a stamp that failed) never opens the door.

```pycon
>>> other_box_window_s(LanderSettings(interval_minutes=15))
2820.0
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### crowsnest.lander.owner_of(forge)

The box that last claimed the repository, or `''`.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.parse_handoff(comments)

The last hand-off marker among `comments`: `{session, name, host, at}`, or `{}`.

```pycon
>>> parse_handoff(['hi', '<!-- crowsnest-lander handoff session=abc name=lane-2 host=mac at=2026-12-03T10:00:00+00:00 -->'])
{'session': 'abc', 'name': 'lane-2', 'host': 'mac', 'at': '2026-12-03T10:00:00+00:00'}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.lander.pick_batch(ready, size, `*`, default)

Up to `size` changes, whole stacks only, the stack holding the oldest hand-off
first. A stack bigger than `size` rides alone when it comes first. `size` 0
takes every ready change: the whole pending set is validated first, and mergeset
searches inside it only when it fails.

```pycon
>>> q = lambda n, base='main', at='': Queued({'number': n, 'baseRefName': base,
...     'headRefName': f'b{n}'}, {'at': at})
>>> [c.number for c in pick_batch([q(3, at='2026-01-02'), q(1, at='2026-01-03'),
...     q(2, 'b1', '2026-01-01')], 2, default='main')]
[1, 2]
>>> [c.number for c in pick_batch([q(1, at='2026-01-01'), q(5, at='2026-01-02')], 1, default='main')]
[1]
>>> len(pick_batch([q(n, at=f'2026-01-{n:02}') for n in range(1, 21)], 0, default='main'))
20
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Queued`](#crowsnest.lander.Queued)]

### crowsnest.lander.queue_name(repo)

The repository’s name in `crowsnest queue`.

```pycon
>>> queue_name('me/app')
'lander-me-app'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.quiet_limit_s(settings)

How long a tick may go without starting or finishing a gate run and still beat:
one run with every retry at `timeout_minutes`, plus one `interval_minutes`.

```pycon
>>> quiet_limit_s(LanderSettings()) / 3600
4.25
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### crowsnest.lander.rebased_tree(checkout, `*`, old, new, heads, validate, worktree=None, note=None)

The tree of the batch `heads` rebased from `old` onto `new`, checked once by
`validate`: `(tree, "")`, or `("", why)` when it cannot be landed this run.

Only a move that is safe to build on is taken: `new` must descend from `old`,
the commits between them may change no file the batch changes (a change there may
break what the batch relies on in ways its own files do not show), the batch must
still merge cleanly, and the gate must pass on the result. Anything else, the batch
stays queued for the next tick, which validates it from the start.

The gate runs here, on exactly the tree returned, and not through mergeset’s
`analyze` (#607, tried and reviewed): that is a search. It orders the batch itself,
so it can gate another tree than the one that lands; it looks for the culprit after a
failure, unpaced, in the landing step; and it logs a failure nobody confirmed, which
the next tick would believe and send a good change back for.

`why` is posted on the pull request, so it names a failure’s kind only (#716): its
own words, which can name this machine’s folders, go to `note`.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.lander.remember_hand_off(repo, `*`, path=None, now=None)

Record that a session on this box handed a change to `repo`’s lander, so
`crowsnest queue` lists that lander though it never ran here (#674). One file per
repository ([`slug()`](#crowsnest.lander.slug)), holding its name and dated by its time, so two sessions
handing off at once never lose each other’s record.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.lander.run_deadline_s(settings)

The longest one gate call may run (#645): every attempt (`retries + 1`) of
every stage (two with a `setup` command, each bounded by `timeout_minutes`),
plus [`RUN_GRACE_S`](#crowsnest.lander.RUN_GRACE_S).

```pycon
>>> run_deadline_s(LanderSettings()) / 60
245.0
>>> run_deadline_s(LanderSettings(setup="npm ci")) / 60
485.0
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### crowsnest.lander.run_in_group(argv, `*`, cwd=None, input=None, timeout=60, groups=None)

`_run()`, with `argv` in a process group of its own: past `timeout` the
whole group is ended (SIGTERM, then SIGKILL), helpers `gh` started included, and
[`LanderError`](#crowsnest.lander.LanderError) says so. With `groups`, the call is started and recorded
there, and refused once they are closed.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.send_back(forge, change, why, `*`, tell, repo, folder=None)

Take `change` out of the queue, and say why on the PR and to its session.

The label’s removal may be done though its answer was lost, so the change is read
again: one that is out of the queue is told why, whatever was answered. With the
lander’s state `folder`, a reply that fails is owed, and the next tick gives it.

There, one handed off again since it was read stays queued: `why` is of the other.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.lander.slug(repo)

A file-system name for `owner/name`.

```pycon
>>> slug('Me/Busy-App')
'me--busy-app'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.stacks_of(ready, `*`, default)

`ready` grouped into stacks, parents first; a change based on a branch that is
neither `default` nor a ready change’s is left out (it waits for its parent).

```pycon
>>> q = lambda n, base='main': Queued({'number': n, 'baseRefName': base, 'headRefName': f'b{n}'})
>>> [[c.number for c in s] for s in stacks_of([q(2, 'b1'), q(1), q(3), q(4, 'gone')], default='main')]
[[1, 2], [3]]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Queued`](#crowsnest.lander.Queued)]]

### crowsnest.lander.stop_descendants(\*, grace=10.0, listing=<function descendants>)

Stop every process below this one that leads or sits in a process group of its
own (a gate run: mergeset starts each in its own session): SIGTERM to each such
group, then SIGKILL to what is still listed after `grace`. A process in this
process’s group (the lander’s own `git` and `gh` calls) is never signalled: a
killed `git merge-tree` reads to mergeset as a conflict, which it keeps. Returns
the pids it signalled. Nothing without process groups.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`int`](https://docs.python.org/3/builtins/functions.html#int)]

### crowsnest.lander.switch(repo, on, `*`, forge=None, tell=None)

Turn `repo`’s lander on or off: one variable on the repository.

Turning it off sends every queued change back (“land it yourself”), so nothing
waits for a lander that will not come.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.lander.tick(repo, \*, settings=None, forge=None, analyze=None, validate=None, depends=None, tell=None, load=<function \_load>, now=None, state_dir=None, queues_dir=None, dry_run=False, only=(), host=None, deadline_s=None, run_s=None, stop=None, watch_every=None)

One pass of the lander over `repo`: collect, validate one batch, land, reply.

Returns what it did, JSON-able: `state` (`off`, `busy`, `waiting`, `idle`,
`base-red`, `landed`, `halted`, `error`, `dry-run`), and the ids landed,
sent back and held. It also writes the queue status and, for a batch, one line of
`runs.jsonl`. It never raises: a failure is `error` with a `note`, and the next
tick starts again from the forge’s state.

`dry_run` validates the batch and says what would land and what would be sent
back, writing nothing to the forge, telling no session and leaving the queue status
alone; it also runs on a repository that is not enrolled, over the PRs in `only`
(labelled or not), which is how a repository is measured before it is enrolled. Its
`runs.jsonl` line is marked `dry_run`.

Before anything is paid for, a tick refuses (`error`) a checkout that does not
exist or fetches only some branches, and a default analysis without mergeset; and a
tick that is not a dry run refuses (`elsewhere`) while another box carries the
repository ([`elsewhere()`](#crowsnest.lander.elsewhere); `host` is this box, default [`box_name()`](#crowsnest.lander.box_name)). A dry
run is never refused for that: it is how a lander is tried on the box it moves to.

A tick has a deadline (#645, `deadline_s`, default [`tick_deadline_s()`](#crowsnest.lander.tick_deadline_s)), which
the queue status carries as `deadline` while the tick runs, with its `stage`,
when it `began` and the `gate_run` under way (which one, since when), so that a
tick that is long but moving can be told from one that is hung:
past it the status reads as stopped, and a tick still validating has its processes
stopped (`stop`, default [`stop_descendants()`](#crowsnest.lander.stop_descendants)) and ends `waiting`, landing
and sending back nothing (`_Deadline`).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.lander.tick_budget_s(settings)

How long one tick may keep starting gate runs: `tick_minutes`, else every
evaluation it may spend at `timeout_minutes` each (`max_evaluations + 1` runs),
so by default only the load defers a tick. A budget shorter than the runs a batch
needs would defer it every tick and start again from scratch (the red-base search
and narrowed runs keep no log between ticks).

```pycon
>>> tick_budget_s(LanderSettings()) / 60
840.0
>>> tick_budget_s(LanderSettings(tick_minutes=45)) / 60
45.0
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### crowsnest.lander.tick_deadline_s(settings)

The longest a tick may run by its settings (#645): its budget for starting gate
runs ([`tick_budget_s()`](#crowsnest.lander.tick_budget_s)), plus one gate call at its limit
([`run_deadline_s()`](#crowsnest.lander.run_deadline_s): every stage and retry), plus one `interval_minutes`. A tick still running past it is hung in some step no
timeout bounds: `_Deadline` stops its gate runs, and the queue status reads
as stopped from then ([`crowsnest.queues.stopped()`](crowsnest.queues.html.md#crowsnest.queues.stopped)).

```pycon
>>> tick_deadline_s(LanderSettings()) / 60
1100.0
>>> tick_deadline_s(LanderSettings(tick_minutes=120)) / 60
380.0
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### crowsnest.lander.tooling_problem(`*`, find_spec=None)

What the default analysis lacks, or `''`: mergeset must be importable where
crowsnest runs (the `integrate` extra), or every tick fails on import (#635).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.tree_of(checkout, ref)

The tree object id of `ref` in `checkout`.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.unreadable_depends(body, `*`, repo)

Why a `Depends-On` line of `body` cannot be read, or `''`.

The parser is the tick’s own (`mergeset.depends.declared()`), so a line accepted
here is not sent back for its wording, as long as the hand-off’s machine and the
tick’s run the same mergeset. Without mergeset nothing is checked here: the tick says
what it can.

```pycon
>>> unreadable_depends('Depends-On: #12', repo='o/app')
''
>>> unreadable_depends('Depends-On: #12 (stacked: merged in)', repo='o/app')[:46]
"cannot read '(stacked: merged in)' in a Depend"
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.why_dropped(change_id, analysis, `*`, landed=(), base_checked=True)

Why mergeset kept `change_id` out, in one sentence, or `''` when it was not
proven bad against what landed: then the change stays queued.

A failure alone counts only when the base was checked this tick; a failure (or a
textual conflict) with other changes only when every one of them landed.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.without_folders(text, `*`, home=None)

`text` with each absolute path cut to its last part: a gate’s own words are
quoted on the pull request, and must not name this machine’s folders there. `home`
(default: this user’s) is known, so a path under it is told whatever it holds.

```pycon
>>> without_folders("Error: Cannot find module '/srv/me/worktree/src/a.js'")
"Error: Cannot find module '…/a.js'"
>>> without_folders("src/a.ts(3,1): see https://example.com/a/b and tests/x/y.py")
'src/a.ts(3,1): see https://example.com/a/b and tests/x/y.py'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.lander.without_known_failures(batch, failed, `*`, default)

`batch` without the second half of each set in `failed` it holds whole, at the
same heads: that set would fail again, and its first half goes on with the search
where the last tick left it. A stack is left out whole: a parent gated without its
child can fail alone and be sent back for it.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Queued`](#crowsnest.lander.Queued)]
