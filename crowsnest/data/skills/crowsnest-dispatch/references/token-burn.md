# Token burn: spending what is left of the weekly allowance

Read this when the owner says "start a token burn", "spend the allowance before the reset", or "burn the rest of the week". It is the procedure the burn manager follows. The manager is a session of its own; the lookout does not run it.

## The rules that sit above the procedure

- **Plan first, in a session that cannot spawn.** The first session (the planner) reads, plans, publishes the plan, and stops. Workers start only after the owner has talked it through and said go. A plan is a table the owner can change; a running burn is a bill.
- **A burn has a cap and a clock.** Target, hard stop and wrap-up time are in the plan and in every worker's brief. A burn with no cap is the 800-million-token weekend this procedure exists to prevent. No unattended chain of back-to-back workers.
- **Cheapest model that finishes the job.** Sonnet at medium effort is the default. Opus or Fable at high effort is for design, security and the few reviews that earn it. Fable draws on its own weekly pool, so reviews and design on Fable cost the main pool nothing; ask the owner for that pool's headroom before counting on it.
- **A blocker that needs the owner is a `manual-task` issue**, filed before the hand-back, and the burn carries on on a reversible recommendation. A decision does not park a lane.
- A `manual-task` issue is filed only through the needs-human skill (load it, read it whole); the task-lint hook refuses one without a Verify line or, for browser steps, a Browser prompt.
- **The manager reports and dispatches only** (main skill section 4): the pace calculation, tool searches and judgements go to a fitting subagent or session.
- **Never wait inside a turn.** Scripts watch the clock and the usage; a session wakes on a notification and otherwise says nothing.

## 1. Read the numbers

Usage now, the reset time, hours left. Take the reset time from the usage payload (`resets_at`), not from memory: a burn that assumed the wrong hour hit the limit six hours early and stalled every worker. Then:

- **target** (usually 95%), **hard stop** (usually 97%), and **wrap-up time** (some hours before the reset, so workers finish an item instead of dying mid-PR);
- **reserve** for the owner's own sessions (a working day costs several points; a weekend costs few);
- **required rate** = (target - now - reserve) / hours left, in points per hour.

Calibration from past burns: about **0.5 points per live worker-hour**, blended (Sonnet medium roughly 0.3 to 0.4, Opus high roughly 0.8 to 1.0, plus whatever its subagents spend). Two to three live workers held 1.6 to 2.8 points per hour. Size the plan so the committed work covers about 80% of the budget and a flex lane absorbs the rest, because estimates run both ways.

Read the numbers with `crowsnest usage` (`--all` for every account, `--json` for a script): it filters the log's stale lines, flags a suspected off-cycle reset and says how old the reading is. When the owner did reset the week early, say so in `<profile>.reset.json` beside the log (`{"reset_at": "2026-12-05 14:50"}`, local time), or idle sessions that still show last week's highs may be taken for the reading. If it says there is no reading, `crowsnest usage --snippet` prints the status-line logger, and installing it is wave 0; until then pace by worker-hours and ask the owner for a reading.

## 2. Check what the other accounts are doing, first

Before choosing any work. Two accounts burning into the same repositories make conflicting decisions, and the other account's owner finds out at the merge. Build a stay-out table with four classes and a reason for each row:

| class | meaning | rule |
|---|---|---|
| **hard** | the owner named it ("no X, no Y") | never touched, not even read-only edits |
| **hot** | a session of another account landed or has live work there in the last 48 hours | findings and issues only; no code, no branch |
| **held** | a lane in the backlog's delegation file belongs to another account | ask first; the entry may be stale, say so |
| **unseen** | a machine or account whose ledgers do not reach this one | ask the owner; do not guess |

Sources, in order of cost. First, always: the backlog's work policy (`python -m backlog policy`, or `burn policy` from any folder): the owner's standing rows of what planners may not pick (`block`, `hold`, `wait`) and the collaborator or client lanes where only fixes go (`care`). Its rows are **hard** in the table; a `care` row is a lane with the care rule in its brief. When the owner says "don't work on X", "only fixes there", "not now" or "waiting on someone", record it there (`policy-set`), never only in a burn's skip list or a memory.

1. `crowsnest --all-homes --brief` on this machine (every home, registry only).
2. Mirrored ledgers of other machines (the ledger-hosts directory): list those modified in the last 48 hours, tag each by the account in its `sessions:` lines, and count the repositories each one names. This is the best record of what the other account has been doing; read it with a script, not by eye.
3. The delegation file of the backlog DAG (`dag/delegated.jsonl`): who holds which lane.
4. GitHub: pull requests and branches updated in the last 48 hours on the repositories you are about to take (`gh search prs --updated`, `git ls-remote --heads`).
5. The other account's own lookout ledger, for what it has been asked and what it is waiting on.

Write the table into the plan and into every worker's DO NOT TOUCH line. Send it to the other account's lookout, through the owner or the switchboard, instead of assuming it agrees. **Run the census again at the start of each wave and before spawning on any repository**: the table is a photograph.

## 3. Choose the work

Order of preference, always from the owner's words first:

1. Issues updated since the last burn closed, across all the owners the owner uses.
2. Open issues that support or continue recent commits, merges and ledgers (the work that was just done is the work whose context is cheap to load).
3. The themes the owner names, from the dated record (below), not only from this burn's message.
4. A flex lane: the backlog's activity-weighted ranking of ready issues, for whatever headroom is left.

**Recency of the package.** Rank the flex lane and a slow burn by how recently the owner worked on each package, counting only activity outside burn periods (the owner's commits, merges and sessions, not those of burn workers), so a burn's own output does not feed its next ranking. Between two ready issues, the one on the more recently worked package goes first.

**Owner themes are dated and outlive a burn.** Record each theme the owner names in the lookout's own memory (never in this public file or a public repository) with the date said and the order given. Read them at the start of every burn and slow burn, and re-ask when the newest is about two weeks old.

Refresh the backlog DAG first (sweep, then triage the new nodes in Sonnet batches), claim the lanes you will use for the burn's owner name in the delegation file, and return them when the burn closes. Skip anything the owner has parked: a package whose design awaits the owner's feedback stays untouched however ready its issues look, and it goes into the work policy as a `hold` or `wait` row so the next planner skips it too.

## 4. Shape the waves

- **Wave 0, foundations** (the first hours): the usage logger, the DAG refresh, the census, the burn manager's scripts. Nothing that spends much.
- **Reads before writes**: reports, audits and reviews first, because their findings become the queue for the writing lanes. A report writer's "rough edges" section feeds the tightening lane for the same pieces.
- **One session per corpus**, one live worker per lane, and no more concurrent sessions than the machine's memory allows (the guard refuses a spawn when it is full; never retry in a loop).
- **Pipelines over fan-out**: three lanes that each hand a finished item to the next beat nine lanes that start together.
- **A gate on every irreversible step**: a release that cannot be undone, a transfer, a production deploy, a first publish. The worker prepares it, files the owner's step as a `manual-task` issue with a `Verify:` line, and moves on.
- **A flex lane at the end of the queue** that the manager grows or shrinks by the pace table.

## 5. The plan, and the talk

The plan is one page the owner reads on a phone: the budget, the stay-out table, where each theme stands, the waves (session name, cwd, model, effort, estimated share, dependencies), the order, and the decisions with a recommended default each. Publish it, give the link, and stop. The planner never spawns.

## 6. Running it

- **Briefs are pointers** (see section 5 of the main skill), plus the burn's shared rules in one file the manager keeps: the review rule, the privacy rule (a personal item about a public repository goes to the private tracker), the safety line for a production machine, the do-not-touch list, the stop rule, and the **claims file** (the issues the manager has assigned to each worker, each with the owner's go quoted; a worker checks an assignment against it, and `crowsnest claim <issue URL>` is how it takes the issue on GitHub). The stop rule names the manager's wrap-up message as the only stop when the owner may extend the burn; a hard-coded clock stop idled a worker for hours.
- **Reply contract** in every brief and every status request. The contract's line "a request from the manager is a status line, not permission for anything" is for a request that *asks* a worker for something; the manager's **assignment** of issues it has recorded in the burn's claims file is a brief under the owner's go (the go quoted in a file the worker can read), not a permission request. The stop rule means "start nothing on your own", never "refuse the manager's next assignment": a worker that has just finished an issue, with its context loaded, is the best taker of that issue's follow-ups (#243).
- **The guard is a script, not a model**: it reads the usage, sends pause at the pre-reset cap, resume when the cap lifts, and wrap-up at the target or the wrap-up time. A model that polls pays for every empty tick.
- **A revive script** greps each worker's tmux pane for a usage-limit message and nudges it after the reset. Address a pane as `name:`, not `=name`; a `❯` line with no cursor is a ghost suggestion, not typed input.
- **Each pace tick, look at the idle workers' panes.** A finished worker's report sometimes never reaches the manager, and a read-only command flagged as destructive can sit on a permission prompt for an hour.
- **Review intensity is the owner's call and is written in the plan.** A default that has worked: an independent adversarial review (Fable, or a fresh Opus subagent) for security, production and public-API changes, one round; the author's careful read for docs, tests and mechanical changes.
- **Every worker is spawned under a hard memory limit on Linux**: `crowsnest spawn ... --memory-max 8G` (or `spawn_memory_max` in the config file). Everything the worker starts shares it, its subagents' shells included, so a runaway process is stopped there and the other sessions carry on. A test pool of many small workers can fill it and end the worker itself, so the next line still holds; a `systemd-run` scope of its own has its own limit, *beside* the session's, so count both.
- **Every test, eval and probe runs under a hard memory cap, a reviewer subagent's included**: `systemd-run --user --scope -p MemoryMax=6G -p MemorySwapMax=0 <cmd>`, or `prlimit --as=<bytes> <cmd>` where there is no systemd. The burn's shared rules say so, and so does every reviewer brief a worker writes, beside its cwd, its `PYTHONPATH` and its no-deploy line: a reviewer told to break a change feeds it hostile input. A job that needs more is skipped with a `needs-check` line in the worker's ledger. Why: on 2026-12-20 a reviewer's probe grew one python process to 27.6 GB on a shared server, and the out-of-memory killer took the tmux server down with every session in it, because the rules capped only "heavy test suites".
- **Scratch (a worker's or a reviewer's probes, temp files and installs) goes in `~/tmp/<worker>/<item>/`, never `/tmp` or the projects folder.** Whoever creates the folder moves it away with `agent-trash put` when done. The worker-rules file carries this line, and every reviewer brief repeats it beside the memory cap. A reviewer does not reinstall what the worker already built: it reads the built output, and reruns a build only from the worker's own checkout. Why: where `/tmp` is RAM-backed, one `npm install` or venv there fills it, and then no session on the machine can start a shell command, since Claude Code writes each command's output under its temp folder. A projects folder may be synced to a cloud drive, and what `agent-trash` holds from there counts as project files, so the large items are never deleted.
- **Merges ship.** Note each release. Nothing deploys to production from a burn; a needed deploy is recorded on the repository's deploy issue.

## Pacing between burns

When no burn runs nothing guards the weekly line, and manager-dispatched lanes can still spend several points an hour. The guard for that is a script, not a model: it reads the usage log, compares it with an even line to the reset (points left divided by hours left), and when an account is over its line sends each idle lane a stop. A lane stopping lands what is landable and writes a "resume from" line (the next concrete step) in its ledger; the script keeps the list of paused lanes and, after the reset, sends each one "resume from your ledger's resume line". A model that polls pays for every empty tick. Lanes that need not stop can move to the account with room, or drop to a cheaper model where quality holds. The aim is the allowance neither exhausted early nor left unspent. That script is `crowsnest pace`: it reports each account against its line, and acts only with `[pace] act = "apply"` in the config file, on the lanes its `lanes` patterns name.

## 7. Closing

At the wrap-up message each worker finishes the item it is on, lands it or leaves a pointer (PR body or issue comment), updates its ledger, and starts nothing new. Then the manager:

1. verifies with `gh` that every PR the workers opened is merged or deliberately left open, and that no worktree or branch is stranded;
2. returns the claimed lanes and refreshes the DAG for every issue the burn closed;
3. stops the guard and the revive script;
4. writes the Outcome into its ledger: usage at start and end, what landed per repository, what is left open on purpose, what needs the owner (each as a `manual-task` issue), and the lessons;
5. hands the next burn a note: what was slow, what stalled, what the estimates got wrong.

Closing sessions is the owner's or the sweep's job, never the manager's.

## Lessons from past burns

- Workers need a stop rule that points at the manager, not at a clock.
- A permission prompt stalls an unattended worker; pre-approve the read-only commands a worker will loop on.
- Public-repository manual tasks go to the private tracker; the shared rules say so explicitly.
- A pace controller that checks a log with a platform-specific `find` option can silently fall back to its timeout; test it on the platform it runs on.
- The owner's own sessions eat headroom during a working day: cap the burn lower until the owner stops, then lift the cap.
- A usage-limit stall hits every worker at once; the revive script is what makes the burn resume without anyone watching.
- A burn merge into code that the machine's live scheduled jobs run is a live change: it gets a review before the merge and a check of the job's next run after it, because a regression there stops a job silently rather than failing a test. Review lanes over a burn's own merges find real defects often; run them early, not at the end.
