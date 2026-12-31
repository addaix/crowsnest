---
name: crowsnest-dispatch
description: >-
  Hand a corpus of work to a Claude Code session instead of doing it yourself. Use when
  the watching (crowsnest) session is asked to start work somewhere, when a conversation
  about one project has run long enough to belong in that project's own session, or when
  an existing session should be given the next thing to do. Also use in ANY session whose
  task spans several repositories or needs a long implementation: the user prefers one
  session per corpus and a small current context. Triggers on: 'start a session in X to
  do Y', 'get someone working on this', 'have X do the next issue', 'spin up a session
  for', 'tell the parser session to', 'hand this off', 'who should do this', 'take this
  over to that repo'. Covers naming, scoping (cwd and add-dirs), the model, the brief,
  spawning, subscribing to the finish, recording it. Also the token burn ('token burn',
  'burn the allowance'): see references/token-burn.md.
---

# crowsnest-dispatch — handing a corpus of work to a session

![crowsnest-dispatch on one card: what it does and how it fits, for people](card.svg)

You do not do corpus work. When work needs doing, a session in that working directory
does it, and you go back to watching. This is how you hand it over.

**The one thing to get right:** the brief is *pointers*, not prose. Everything you retype
into a brief is context you paid for twice and that the session cannot verify. Give it
URLs and paths and let it read them.

## 1. Does a session already exist for this corpus?

Run `crowsnest` (or ask the scout) and look for a live session in that working directory.

- **One is there and `idle`** → message it. No new session.
- **One is there and `busy`** → queue nothing. Either wait for the idle notice, or tell
  the user it is mid-turn and ask whether to interrupt it.
- **One is there and `waiting`** → it needs its human, not more work. Tell the user what
  it is waiting for; that is the blocker.
- **None** → spawn one.

**One session per corpus.** A second session on the same repository is allowed only in its
own git worktree, on a disjoint set of files, and only when the split is written into both
briefs. Parallel workers on the same files make conflicting implicit decisions that nobody
sees until the merge.

## 2. Name it

The name is the address for everything afterwards — the roster row, `crowsnest show`,
`SendMessage`, and its ledger file. Pick a short, unique, lowercase one that says the
corpus and the job: `parser-tests`, `tw-deploy-fix`, `cn-ledger`. Never reuse a live name.

## 3. Scope the session: what will it be able to see?

A session loads what its scope lets it load, and it will not go looking for the rest. If a
`session-scoping` skill is installed (the author's fleet ships one), it has the verified
facts and the full checklist; the four decisions that belong on every dispatch line are
these.

- **The cwd decides which `CLAUDE.md` files load**: the user's, the cwd's, and every
  ancestor's. An `--add-dir` contributes its *skills* but **not** its `CLAUDE.md`. So pick
  the cwd for its instructions: a group root (`$PP/g/<group>`) for cross-package production,
  so the group's routing document loads; a package root for work inside that package.
  Never `$PP` itself (it loads this lookout's instructions and none of the work's), and
  never a working folder (nothing loads). Working documents still go to
  `$PP/_agent_work/<corpus>/` by path.
- **Add-dirs are for editing and for skills, and each one widens the skill listing.**
  Past about 1% of the window the listing shows the least-used skills name-only, without
  the sentence that says when to load them. Add what the session must edit; name what
  each add-dir is for.
- **If the routing document is not under the cwd, make it the brief's first Read**
  (`Read $PP/g/<group>/workspace_overview.md first`), and **name the two or three skills to
  load first** (the group's overview skill, the package skill, and any always-read protocol
  skill the fleet has). A skill named
  in the brief is invocable even when the listing dropped its description.
- **Consult the fleet SSOT while writing the brief**, so the brief carries pointers to the
  owning packages rather than your guess: `priv group ls`, `priv group show <group>`, the
  group's overview, `ir discover skills "<what the task needs>"`, `ir discover reports "<the need>"` for research already done, or whatever registry the
  fleet keeps for who does what.

The case that produced this step: a production session spawned from `$PP` with its group
as an add-dir and "use whatever fleet package fits" in its brief saw 318 skills (44 with
descriptions), never loaded the group's routing document, and wrote scripts for what two
packages already did. The scope, not the doctrine, was the first thing wrong.

## 4. Choose the model before the brief

**Fable is for solving hard problems, and for design and planning that needs intelligence.**
Everything else runs on the cheapest model that finishes the job. Decide this *before* you
write the brief, because the brief you copy from was written for a different kind of work.

| The work is | Model and effort | Shape |
|---|---|---|
| Design, architecture, novel debugging — no procedure exists yet | Fable or Opus, effort `high` | one session, thinking |
| Applying a documented procedure across repositories — a sweep, a migration, a rollout | **Sonnet, effort `medium`** | **sequential, one corpus at a time** |
| A bounded review, or one judgment call the worker flagged as hard | Opus, as a **subagent inside the worker** | short prompt, narrow question |

**Never copy `--model` from the previous brief.** A work-package template carries the flags of
the task it was written for; a sweep dispatched with the design session's `--model fable --effort high`
costs many times what it needs to and can burn a week's allowance in an afternoon. State the
model and the reason on the dispatch line: *"sonnet, medium — procedural, the skill is the
procedure"*, *"fable, high — no procedure exists for this yet"*.

**Parallel fan-out is not a goal.** Four sessions on four repositories is four times the
spend for a wall-clock win the user did not ask for, and four times the blast radius when
the procedure turns out to be wrong on repository one. Run one corpus at a time unless the
user asks for parallel — and when a corpus is a fleet, let the first one land and be read
before the second starts.

**A session whose job is to dispatch** (the lookout, a burn manager) is run on a cheap model
on purpose, so it only reports and dispatches: every search, calculation and judgement goes to
a subagent or session whose model and effort fit it, and "X does not exist" is a finding a
subagent returns, never a dispatcher's guess (#208).

**Then choose the account: your own, by default.** A dispatcher spawns on the account it
runs on (the iqc lookout on iqc, the twc lookout on twc), because the owner expects work he
asks one side for to run on that side. Spawn on the other account only when the owner names
it, or a plan he approved (a token burn, a handover) says so. `crowsnest usage --all` prints
each account's weekly percentage and hours to its reset: when your own account cannot carry
the job before its reset, say so on the dispatch line and ask, rather than switching on your
own. Sessions message each other across accounts, so sitting beside another session on the
same account buys nothing. `crowsnest spawn` prints the same comparison under its
confirmation row, and warns when its account is at 75% or more of the week with more than
two days to its reset. A spawn never changes account on its own: pass `--profile` to choose.

## 5. Compose the brief as pointers

Six parts, in this order, and nothing else:

1. **Scope** — the cwd and why, the add-dirs and what each is for, the document to Read
   first, the skills to load first (step 3).
2. **Where to look first** — issue URL, discussion URL, a file path, a ledger path.
   Before spawning for an issue or PR, read who holds it: `crowsnest claims <URL>`, and
   pick another if it is held. A holder is named by session id: `crowsnest show -a <id>`
   says how far it got (on its machine), `crowsnest tell -a <id>` can hand it the new
   request instead of starting a second session on the same issue, and the comment's
   "who is this?" link is what you give the user. The brief then carries the line *claim it first:
   `crowsnest claim <URL>`; exit 3 means another session has it, so stop and report*
   (the worker claims, never the dispatcher: the claim names the session doing the work).
   **When the request came from an item on the owner's capture pile** (the
   `openloops-pile` skill), give the pile item's URL and the routed issue's, and the line
   *route it per `openloops-pile` §2-3 (an issue in the owning repo, or `work`), post
   progress per §5, and close it with the evidence when the work lands*. Without it the
   worker lands the work and the item stays open on the pile, still counted by the nudge.
   Add where the worker keeps its working documents (research, reports, analyses) when
   they are not for the repo's `docs/`: `$PP/_agent_work/<corpus>/`, never a new
   `~/.local/share/<name>/` folder, which is for packages and apps only (the
   `app-data-lifecycle` skill owns the rule).
   **When the work may be new** (a system, app, package, feature, module, skill or
   agent, in a new repo or an existing one), add its prior art: the path of the
   prior-art record if one exists, else the line *before designing, run the prior-art
   step (the `prior-art` agent where the fleet has one: components and past research
   in one sweep), write its record, and cite its `extract:` rows in the design*. A
   worker told only "build X" searches for components and skips the research the
   fleet already holds; a brief that says "Read REQUEST.md first" gives a hook
   nothing to match, so this line is the only trigger the worker gets.
3. **What "done" is** — the acceptance line, copied from the issue, not paraphrased. For a
   production task ("make this", "render that") done includes the fleet check as a step
   with an output: *before writing any script, list in your ledger the components and
   skills found for each part; a part with none is an issue (`gap-to-issue`), not a
   script.* "Use whatever fits" is satisfied by the first fit; a required list is not.
4. **What not to touch** — the files another session owns, if any. When the corpus is a **public** repository and the brief carries a private example (a link, a query, a page title, a sample of the user's data) for the worker to test with, mark it *live check only: never in tests, fixtures, commits or PR text*. Otherwise the worker models its fixtures on it, and a paraphrase of private content ends up in public history.

   When the request or the brief names a non-public source (a page, file or document the public repository's readers cannot see) and the corpus is a **public** repository (`gh repo view <owner/repo> --json visibility -q .visibility`), add these two lines to the brief, word for word, with the source named:

   ```
   Private sources: <path or title of each non-public source the request or the brief names>
   Make anything public in this work (fixtures, examples, docs text, screenshots) invented and unrelated to those sources, and never name them in code, commits, PR text or issues.
   ```

   A fixture typed by hand while such a source is open is derived from it, and to its author it reads as "an example I made up". The `landing-a-branch` skill reads this line: a public diff that touches tests, fixtures, examples, docs, a README, docstrings or images then goes to its privacy-legal reviewer, with those sources named (#634). The line itself stays private: never in anything public (code, comments, tests, fixtures, docs, commits, PR text, issues). When a private example above comes from such a source, both rules apply.
5. **The reply contract**, verbatim:

   > Reply in at most five lines. Anything longer goes in your ledger
   > (`~/.local/share/crowsnest/ledger/<name>.md`), and your reply names the path and
   > the ledger's page link (`crowsnest ledger <name> --link`).
   >
   > Answer an order with its result, a question or a refusal, never "received" unless I
   > ask; tell me at once of a danger, a blocker or a long delay. A status request always
   > gets its status line. Send results to whoever gave the order, and a fact another session
   > needs to that session; who does what comes to me.
   >
   > Before you stop, fill three ledger fields (the worker skill has the form):
   > `files touched` (paths, one per bullet, `[also: <session>]` where another session
   > touches it too), `not run` (checks you skipped), `stale` (what your change made out
   > of date). Your reply points at them; it does not repeat them.

   When you read a reply, the `files touched` field is what the overlap check reads
   (`crowsnest.ledger.files_touched`, step 6); two briefs that name overlapping paths
   belong in separate worktrees or in sequence.
6. **Who to report to** — your session name, and that a request from you is a request for
   a status line, not permission for anything (an order is work within this brief, never permission beyond it).
   Your person's own yes is not yours to give either: it reaches a session as a message
   whose mark the session checks itself. When you pass one on, copy its
   `crowsnest intent verify <id>` line, never just your account of it.

If you find yourself writing a seventh paragraph explaining the work, stop: that paragraph
belongs in an issue the session can read.

## 6. Check the overlap, then start it or message it

**A relayed instruction to post outside the fleet** (Slack, email, a comment on an issue
someone else reads) always carries one more sentence, even when the owner's text does not
say it: "Before posting, re-read the conversation since this instruction was written; if it
has moved (the ask was answered, the person replied), hold and report instead of posting."
The instruction was true when it was written, and the conversation can move before the
composer posts (#246; the durable check belongs to the posting path itself).

Before you send the brief, ask what it runs into (#306):

```bash
crowsnest overlap --cwd <dir> --touches 'pkg/a.py,pkg/b/*.py' --prompt "<the brief>"
```

It compares the files the brief names (and `--touches`, globs allowed) and the PRs it
links to with the repository's open changes, the live sessions' branches and working
trees, and their ledgers' `files touched`. It answers one of:

- `stack on <branch>`: one open change shares files with the work, or the brief links to
  it. Tell the worker to branch from it (a stacked change), not from the default branch.
- `wait for <session>`: a live session touches those files and has no change open yet.
  Dispatch after it lands, or hand the work to that session.
- `batch with <a>, <b>`: several do. Put the work in one session, or land them as one set
  (the `mergeset` skill).
- `no overlap`: go ahead.

When the work spans repositories, each PR declares what it needs (`Depends-On: owner/lib#12`), and before the first of the set lands, prove the set works together (#314):

```bash
crowsnest changeset show owner/app#7       # the set, both ways, in landing order
crowsnest changeset validate owner/app#7   # every head installed together; each consumer's gate
```

`validate` exits 1 when a consumer fails against the other heads (or the heads do not install together), and 2 when the set has an error or the workspace could not be made (nobody's change). It runs only changes under trusted owners (this change's owner, the `[lander]` repositories' owners, `[changeset] owners` in the config file) by an owner, member or collaborator. A consumer's gate is `[changeset.gates] "owner/name"`, else pytest. A verdict is kept per plan, so asking again costs nothing until a head or a gate changes.

`crowsnest spawn` runs the same check once the session has started (without fetching
the open changes' heads) and prints it under the row, so a spawn you did not check first
still shows it; read that line. The session asking is never compared, nor the one being
started; a file the brief names only to be read (`CLAUDE.md`, `SKILL.md`, a README) is
not counted unless `--touches` declares it. It is advice: nothing is refused, and
`[dispatch_overlap] enabled = false` in the config file silences it on `spawn`. Write the
advice you follow into the brief (part 4, what not to touch).


```bash
crowsnest spawn <name> --cwd <dir> [--add-dirs <dir>,<dir>] --model sonnet --effort medium --prompt "<the brief>"
```

`--cwd` is the scope decision from step 3; `--add-dirs` only what the session edits.

Always pass `--model` and `--effort` explicitly, even when they match your own. Left out,
`--model` is `spawn_model` from the config file, else `sonnet`, which is a guess about
this work rather than a choice (#160); `--model ""` inherits the account's default, the
expensive one exactly when nobody was thinking about cost. A session that spawns
sub-sessions of its own must state both too: say so in its brief. The confirmation row echoes the model it started
with, so read it — that row is your last chance to catch a copied flag.

The row appears in `crowsnest` within seconds, named, in that directory, busy, and
running the way you run: your account and your `claude` binary. `--profile <name>` starts
it on another account instead (`--home <dir>` spells the home out); the row then shows
under that home, so `crowsnest --all-homes` is what finds it. Remote control is on by
default, so the user can reach it from a phone. If the command reports that it could not
confirm the session, do not spawn a second one — run `crowsnest --all-homes` and look
before you try again: a session that started but registered on another account is the one
thing that looks like a failure and is not.

**A refusal (exit 75) means the machine is full** (#171): it already runs its cap of
sessions, or one more would leave too little memory (the config file's `[guard]`). Do not
retry in a loop, and never try to get round it. Run `crowsnest close --finished --all-homes`
(it closes nothing; the machine is shared by every account, and without `--all-homes` a
session looks only in its own home) and propose its `crowsnest close --all-homes -- <ids>`
line to the user as it is; list
its *review* sessions separately, by name, as ones the user may want to read, never inside
that line (their ledgers say nothing, and a guess from their last words is still a
guess). Or hand the work to a session that already exists.
Never run `crowsnest close NAME...` or `crowsnest reap --apply` yourself: closing sessions
belongs to the user or to the guard's timer. Never propose `close --verified`, either: it is the user's own word that
they read a session's ledger and PRs, and it skips the unlanded-work check (#644).

**A machine that serves apps is not for general work.** Where the config file says
`[guard] serves_apps = true` (the machine that serves the user's site, apps, web services
and connectors), a new session runs there only to service an app (processing its open
loops, an import it needs) or because the user asked for it there; `crowsnest spawn`
refuses any other with exit 75, before anything starts. Pick another machine for
everything else, a mostly idle one first. When the work does belong there, say why with
`--for-app "<what it services>"` or `--owner-asked "<the user's words>"`; the reason is
recorded with the spawn. Never add a reason to get past the refusal.

**A refusal that says the folder "is not trusted for this account"** means the `--cwd` (or an
`--add-dirs` folder) was never opened with this account. `--trust` records trust, which is
the user's act: under a permission classifier it may be denied, and a new repository made in
this session is never covered by an ancestor's trust. When it is denied (#296):

1. Do not retry `--trust`, and do not look for another way to record trust.
2. Spawn from a folder the account already trusts whose `CLAUDE.md` suits the work (a group
   root), and say in the brief to work on the repository by absolute path and to commit
   nothing in the repository its cwd belongs to. Its own `CLAUDE.md` and `.claude/skills`
   load only from the cwd, so name them as the brief's first reads.
3. Say in your ledger that the cleaner scope needs the user to open the folder once, and
   name the folder.

For a session that already exists, `SendMessage` to its name from `ListAgents`, with the
same six parts. Idle only — never a `busy` or `waiting` one. First read what it did
lately: `crowsnest log --since 2h --session <name>` (the fleet's event log, one line per
event, no transcript read).

From a script, a scheduler, or anything that has no `SendMessage` tool, use the
switchboard instead: `crowsnest tell <name> --text "..."` (or the text on stdin). It
posts into the session's inbox socket with no model turn, refuses a `busy` or `waiting`
session for you, and records a `message` line in the event log. A session may use it too
when the message should be on the record; it carries no reply address, so say in the
text how to answer.

## 7. Subscribe once, then stop looking

Pass `notify_when_idle: true` on the `SendMessage` (no message needed for a pure, free
subscription) so you are told when this one dispatch finishes. It is one-shot and it
expires; it is not a monitoring strategy. Your ongoing signal is
`crowsnest watch --once --kinds loud` (without `--kinds` where the config file's `[watch]`
table sets its own), run in the background and started again each time it fires.

Do not poll. Do not send "are you done?".

## 8. Record it and let go

Write the dispatch into that corpus's ledger so it survives your next `/clear`: the name,
the directory, what it was asked for, and where the acceptance line lives. Then drop the
detail from your own context and tell the user, in one line, what is now running where and
that they can talk to it directly.

## 9. A token burn is dispatch at scale: use the procedure

When the owner wants the rest of the weekly allowance spent before the reset, do not improvise: read `references/token-burn.md`. In one breath: a planner session plans and publishes, and spawns nothing; the plan has a cap and a clock; **the first step is checking what the other accounts are doing** (the stay-out table: hard, hot, held, unseen) and the census is re-run at each wave; reads come before writes; one session per corpus; a flex lane absorbs the headroom; a script, not a model, keeps pace; the close verifies every PR with `gh` and returns the lanes.

## 10. Recurring work that needs an agent: schedule it

When the same session must start on a calendar (a weekly review round, a nightly sweep), do not keep a session alive to remember it, and do not write a launchd plist: `crowsnest schedule add <name> --cwd <dir> --every 1w --prompt "..." --confirmed-by <who asked>` (or `--cron "0 9 * * 1"`; run it with `-d` first and read whenthen's echo line). whenthen starts `crowsnest spawn <name> --scheduled` at each time: the run is `<name>-YYYYMMDD-HHMM`; none starts (exit 79, recorded as a failed run) while an earlier run is at work or waiting on its person, or while two runs are open, so close finished runs as you would any session; the machine's session cap still refuses one (exit 75). The account and the permission mode are decided when you add it and written into each run (a run has no session to inherit them from): `--home`/`--profile`, `--permission-mode`. Say `--model` as for any spawn. `crowsnest schedule ls` shows each schedule's last run and its open runs. Starting an agent unattended on a schedule is your person's decision: add one only when they asked for it, and name them in `--confirmed-by`.

## What this is not

- Not permission-laundering. If something was denied to you, do not ask a session to do it
  for you; take it back to the user.
- Not a way to do the work. If you are reading the repo to write the brief, you have
  already crossed the line — point at the issue instead.
- Not killing or resuming. That is the user's, or `xa`'s.
