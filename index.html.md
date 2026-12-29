# crowsnest

**One session that watches your other Claude Code sessions.**

A machine running many Claude Code sessions has a question nobody answers: *what are they all doing, and which of them needs me?* Each session knows only itself, the terminal tabs are silent until you click them, and the answer lives in forty scrollbacks.

`crowsnest` reads what Claude Code already writes, the registry it keeps for every running session and the transcript each one appends to, and answers in three tiers, cheapest first. It can also act, by a command you run, a timer you set or a hook you turn on: start a new named session (`crowsnest spawn`), send a message to one that is running (`crowsnest tell`, among others), and end one that is finished (`crowsnest close`, `crowsnest reap --apply`), which can be resumed after. It never writes into another session’s files.

## Start here

```bash
pip install crowsnest          # Python 3.10+. Puts a `crowsnest` command on your PATH.
crowsnest install-skills       # link the skills and the scout subagent into ~/.claude
crowsnest init --hooks         # in the directory you will run the lookout from
```

Run the lookout from a directory of its own, such as `~/lookout`, not from your projects folder. Claude Code loads `CLAUDE.md` from a session’s directory and from every directory above it, so a lookout `CLAUDE.md` above your repositories reaches every session started in one of them and tells it never to do corpus work. `init` counts the git repositories beneath its directory and will not write the file there without `--force`.

`init` writes that directory’s `CLAUDE.md` (the rules that keep a watching session small enough to be cleared at any moment), creates `~/.local/share/crowsnest/`, and — with `--hooks` — adds its hook lines to your `settings.json`, after backing it up and removing nothing. Without `--hooks` it prints them for you to paste. The two that push events (`Stop`, `Notification`) are registered `async`, so watching costs the watched sessions no wall-clock; the `SessionStart` one blocks, because its roster is meant to be read.

Then open a session, name it, and ask in whatever words you would have used anyway:

```bash
claude -n lookout
```

> **what are my sessions doing, and is anything waiting on me?**
```default
## Waiting on you
- xa_needed_or_not (xa, 25m) — input needed

## Just finished
- monitor (proj, 10m) — "The sweep landed. It's the repo-side view, and it's complementary…"

## Working
- openloops: one session, mid-turn on the one-command test.

## Headline
1 waiting on you, 1 just finished, 1 working, 29 idle.
```

That answer is a synthesis. Every row behind it is one the `crowsnest` command printed, and the skill tells the session how to go deeper when a row is not enough: read a session’s earlier turns, ask the session itself, or arm the event stream and be told.

## The three tiers

| Tier       | What                                                                                                                                                                                                             | Costs the watched session   |
|------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|-----------------------------|
| 1. read    | `crowsnest`, `crowsnest show X`, `crowsnest turns X` — the registry and the transcript tail                                                                                                                      | nothing                     |
| 2. ask     | message a running session (Claude Code’s `SendMessage`) and get an answer from its own context                                                                                                                   | one turn of its context     |
| 3. be told | `crowsnest watch`, one line per change; a lookout runs `crowsnest watch --once --kinds loud` in the background and starts it again each time it exits — pushed by Claude Code’s own hooks when they are wired up | nothing                     |

The skill’s rule is to never spend a costlier tier when a cheaper one answers, and never to ask a session that is `busy` or `waiting`.

## The command

```default
crowsnest                          who is alive: waiting on you first, then busy, then idle
crowsnest show <session>           one session: last asked, last said, running now, pending question
crowsnest turns <session> -l 5     the last five turns, oldest first; --before N pages back
crowsnest brief <session>          openloops' dated digest for one session; reads no transcript
crowsnest recap <session>          five lines on one session from disk; costs it no turn
crowsnest live [--out FILE]        what every session is doing now, as the page's live status
crowsnest lineage                  who started whom, as a tree; --backfill recovers it from transcripts once
crowsnest report [--out FILE]      the roster as one phone-readable HTML page, no stylesheet or script
                                   (--fragment: without the document wrapper, for publishing as an artifact;
                                    --interactive: buttons per row and a Refresh, live when published with the db capability;
                                    --plain: ignore what you marked with seen/later/done/note, for a copy to share;
                                    --owed / --blocked: opt-in Owed and Free-to-proceed registers from openloops, which call
                                    GitHub; what it could not resolve reads ?, and without them the page is unchanged)
crowsnest publish [--to DEST]      render that page and send it where you read it: a path, host:path, or [publish] in the config
crowsnest groups [--by project]    every session under a theme ([themes] in the config, else inferred) or a project
                                   (--by session: under the live session that started it)
crowsnest synopsis NAME [--by ...] one group in five timed lines: what needs you, working, finished, silent
crowsnest questions [--unanswered]  what you asked your sessions in the last two weeks, and what each answered
crowsnest item ID                   one ask or answer whole, by the id the page's Copy reference gives
crowsnest find WORDS                a session, ask or approval by a name, a word, an id's start, or 2h / 3d (--kind answer: your own questions)
crowsnest seen|done <session>      you read it / you handled it: until what it asks for changes
crowsnest later <session> 1h       put it off: 1h, evening, tomorrow, or change (--plan "next step")
crowsnest note|undo <session>      a note to yourself; one step back
crowsnest attention export|import  your attention records as JSON, last write wins
crowsnest watch                    one line per change, forever (started, exited, idle, busy, waiting, error)
crowsnest watch --kinds loud       only what needs you; --mute a,b drops sessions; [watch] in the config sets both
crowsnest watch --once             exit 0 after the first tick with a line that passes, resuming from its cursor; --drop/--keep FILE filter lines
crowsnest ledger [<session>]       one session's durable page, or all of them with ages
crowsnest ledger <s> --link         its page on the [ledgers] mirror; --push sends them now, --stale lists the late
crowsnest handoff --out FILE       the page a fresh watcher starts from: asks, sessions and their briefs, the watch filter
crowsnest hook <event>             called by your Stop and Notification hooks; reads their JSON on stdin
crowsnest digest [--cards]         what you have to do, as Markdown: one card per open issue, with every session waiting on it
crowsnest day [--since 24h]       what your sessions did since a time, on every machine that sends its ledgers here
crowsnest tell <session> --text T  message a live session through its inbox (--expects-reply: you wait on its answer)
crowsnest spawn <name> --cwd <dir> start a named session in <dir>, and wait for it to show up
                                   (--profile NAME: on another account; --binary PATH: another claude)
crowsnest schedule add|ls|rm       start a session on a calendar; standing add|ls|rm: a watch that tells a session on one
crowsnest close NAME...            close exactly those sessions, after the reaper's safety checks (--finished: what could be)
crowsnest revive-killed            after a reboot, resume the unfinished sessions whose process is gone
crowsnest keep NAME --cwd DIR      keep a session (the lookout) running: one tick, for a scheduler
crowsnest changeset show|validate  the changes that need each other across repositories, and a test of them together
crowsnest open <session>           raise its terminal on the desktop, or say where it runs
crowsnest init                     this session's CLAUDE.md, the data directory, the hook lines
crowsnest install-skills           link the skills and the scout subagent into ~/.claude
```

`open` is a desktop command – it looks for an iTerm tab or a tmux session and has nothing to raise from a web page. So wherever `crowsnest report` cannot link a session (no Remote Control, so no claude.ai URL), the page shows the `crowsnest open` command that reaches it. You paste that into a terminal; the page never brings the terminal to the front for you.

`<session>` is the name you gave the session with `claude -n <name>`, a unique prefix of one, a session-id prefix, or a pid.

```default
waiting  25m  xa_needed_or_not      xa           input needed · Let me split that into smaller steps.
busy     14m  session_monitor       openloops    → Bash: Run the one-command test
idle     10m  monitor               proj         "The sweep landed. It's the repo-side view…"
-- 32 live: 1 waiting, 1 busy, 30 idle
```

A background session (`claude --bg`) that waits on you but whose process has exited is in no registry, so it is listed under the rows from `claude agents --json`, with the command that attaches to it. `claude agents` reads one account at a time: the plain roster asks this process’s account, and `--all-homes` asks each configured home that is on this machine (each line for another account then names its `CLAUDE_CONFIG_DIR`, and a synced remote home is never asked).

## What needs you, what is safe to close

The roster is not the useful answer. Thirty sessions sorted by status is still thirty things to read; the question underneath it is always the same three.

```default
crowsnest triage --quiet
```

```default
NEEDS YOU (5)
  cn-mergeset          mergeset    (09:12, 3h) [decision] The history rewrite and the PyPI deletions — awaiting go-ahead…
  cosmo_3d_02          cosmograph  (2026-09-10, 5d) [action] attach the two GIFs to #604/#616 bodies (no API for that)…

SAFE TO CLOSE (4)
  cn-cosm-synth        cosm        (2026-09-14 18:40, 18h) Nothing outstanding

WORKING (1)
UNCLASSIFIED — has not said where it stands: 48

-- 5 need you (1 to decide, 3 to do), 4 safe to close, 1 working, 48 unclassified
```

`[decision]` is a minute of thought; `[action]` is a trip to another window. The reason is the session’s own words, so you can check the verdict without opening the session. A `needs_you` verdict in JSON also carries `asks`: each thing the session asks of you, unclipped and with its own `said_at`. The first is the request `reason` quotes, and the rest are the other “for ” sections in its ledger. The asks decide whether an item you marked seen or done has changed.

Every item says **when its words were said**, taken from where they were said. For last words that is the transcript’s time. For a waiting session it is when the registry says it began waiting. For a ledger request it is the date in the heading of the section it comes from. An undated section only has the ledger’s last write, which is an upper bound, and the item says so. `crowsnest report` shows the same time on every row, in your local zone (`--tz` for another), and marks an item *stale* once it is older than `stale_after` in the config file’s `[attention]` table. JSON rows carry it as `said_at` and `said_at_basis`. A session that relays a claim keeps the claim’s own time and never restamps it with its own, because a restamped claim reads as current long after it stopped being true.

**`unclassified` is the honest group, and it is the point.** A wrong “safe to close” is the expensive error — somebody closes a terminal on unfinished work and nothing ever tells them — so a verdict is only reached on *positive* evidence. A session that has not said where it stands is reported as not having said. Nothing infers “finished” from silence, because silence is also what an interrupted session leaves behind.

To be reported well, a session writes the ledger’s `open questions` field, or says “nothing outstanding” in its notes when it is done. The shipped `crowsnest-worker` skill teaches both, so the signal improves as sessions run.

`crowsnest report` organises the page the same way: **Needs you** first, then **Safe to close**, then what is working and what is quiet.

**Embedded assistants.** A program that runs Claude Code sessions as the model behind an assistant (a chat box on a page, a voice loop) marks each session’s working folder with a `.crowsnest-assistant` file (JSON: `host`, `profile`). Such a session lands in its own triage group, `assistant`, never in what needs you, and `revive` leaves it to its host; its transcript is kept like any other. The roster row carries the marker as `assistant`.

## The digest: what you have to do

`crowsnest digest` is the same triage turned into a to-do list, as Markdown: the sessions that need you, regrouped by what they ask. First the ones blocked on an open prompt; then one card per open issue or pull request their asks name, with every session waiting on it, so ten sessions asking about one issue are one card; then asks that name no open issue; and, folded, the rows that ask for nothing or whose issues are all closed. `--finished` adds the reaper’s close line for the finished sessions (slower: it reads git). `--out PATH` writes the file for you to publish.

`crowsnest day` looks back instead: what the sessions that wrote their ledger since a time (`today`, `24h`, an ISO time, on this machine’s clock when it names no zone; `--until` ends it) shipped, left open and decided, one page for all of them. On a machine that receives other machines’ ledgers, set `[ledgers] mirrors` to the folder that holds them (or pass `--mirrors DIR`) and they are read too; a machine that has not sent its ledgers lately is named as such. `--github` adds your pull requests that were merged and the issues you opened, `--json` gives the records, `--out PATH` writes the page. What a session shipped is the lines of its ledger that start with `closed:` or `noissue:` and name an issue, a pull request or a URL (`closed: owner/repo#4 <url>`); `partial:` is listed apart, and `needs-check:` and `needs-deploy:` are what it left for somebody else.

**Two limits, both said on the page.** A ledger’s lines carry no date, so a session whose ledger covers more than the window is marked †: some of its lines may be older or newer. And a ledger is dated by its last writing only, so for a window that is over, a session that has written again since is listed when a time inside its ledger falls in the window, and otherwise named as one that may have worked then.

Whether an issue is open comes from the store `crowsnest publish --refs` fills, so the digest itself never fetches; `--refresh` asks GitHub first about the repositories the asks name, one listing each. An issue whose state is unknown counts as open and says so.

`--cards` adds, for the issues with the most sessions waiting, what to do, a recommendation and a command, made by a local `claude -p` from the issue, the last comments by its owner, members or collaborators, and the asks, and cached until one of them changes. **A command is copied, never composed**: it appears only when it is one whole code span, or whole lines of one fenced block, in the asks or in an issue written by its owner, a member or a collaborator, and never when its own text, or a later comment, says not to run it. A card’s other lines may quote only code and links that same trusted text holds, so a stranger’s issue cannot put a command or a link on your card.

## What you have already dealt with

Triage says what each session needs; it cannot know that you read three of them, put two off until this evening, and handled a fourth. That is a second record, kept apart from the first: yours, not the sessions’, one small JSON document per item under `~/.local/share/crowsnest/attention/`.

```default
crowsnest seen shipper                              read: dimmed until what it asks for changes
crowsnest later shipper evening --plan "after the deploy"
crowsnest done shipper                              handled: hidden until what it asks for changes
crowsnest note shipper "check the benchmark first"  a note to yourself, never an instruction
crowsnest undo shipper                              one step back
```

**Seen and done are pinned to a revision of the item, not a flag.** The revision is a hash of what you would have to decide again — the group, why, and the ask in its own words — and never a timestamp, a tool name, or the session’s latest chatter and the links in it. A session that asks a different question comes back as *changed*; one that merely runs another command does not. *Later* wakes when its time passes or as soon as the item changes, whichever comes first (`--ignore-changes` keeps it asleep through a change), and `change` as the preset means no time at all. Nothing is scheduled: what you see is computed from the record whenever it is shown.

Items are keyed by session id, not name, so a resumed session keeps its record and a new session given an old name starts fresh. The hours behind `evening` and `tomorrow` are an `[attention]` table in the config file (`evening_hour = 18`, `morning_hour = 9`). `crowsnest attention export` and `import` move the records as JSON, the newer `updated_at` winning, which is how a published page’s copy and this machine’s are kept in step. The report page showing this record is the next step ([#55](https://github.com/addaix/crowsnest/issues/55)).

A mark holds only if the page, the verbs and `crowsnest watch` read the item the same way, and that includes the ledgers each session is triaged from. If yours are not in the default place, name them once rather than passing `--ledger-dir` to each of `report`, the verbs and `watch`. `triage`, `roster` and `show` read the same setting, so they agree with the page too:

```toml
# ~/.config/crowsnest/config.toml
[report]
ledger_dir = "~/sync/crowsnest/ledger"   # absolute, or starting with ~
```

In Python the same agreement is one value, `crowsnest.rows.RowContext` (the ledger directory, link resolvers, triage readers, and attention’s identity and material), handed whole as `row_context=` to `tools.report`, the verbs and `watch.events`.

## Every reference, as a link

A session working in `i2mint/mergeset` that writes `#17` means that repository’s issue 17. Nothing in the text says so — but crowsnest knows the session’s working directory, and that is enough to resolve the commonest, least resolvable reference a session writes. So the report renders references as links rather than as text you have to reconstruct a URL from: markdown links the session already wrote out, bare URLs typed by where they point (issue, pull request, discussion, commit, CI run, artifact, Slack), `owner/repo#N`, bare `#N`, and bare commit shas.

`#45` and a link to `pull/45` are one reference, not two, and collapse to the label its author chose. A discussion of the same number does not — it is a different object that happens to share a number. Nothing is fetched: a link is constructed from what the text says and what the directory implies, so a page of two hundred references still costs no network calls.

```default
crowsnest show <session>       # ends with a References section
crowsnest report               # every row's references, linked
```

## Who started whom

A fleet of forty reads as a list of forty until you can see that six of them are one dispatcher’s children. The registry does not record that, so `crowsnest spawn` writes it down itself, at the one moment it is free and certain — the session that ran the command is the parent, and one `spawn` line goes into `lineage.jsonl` naming both ends. That file is deliberately not the hook’s `events.jsonl`, which rotates at 4 MiB: a machine busy enough to have an interesting graph is exactly the machine whose graph would vanish.

```default
crowsnest lineage
```

```default
cn                                . idle    cn
|-- cn-mergeset                   . idle    mergeset
|-- cn-priv-manifest              . idle    priv
`-- cn-cosm-align                 . idle    cosm
    |-- cn-cosm-supply            . idle    cosm
    `-- cn-cosm-synth             . idle    cosm
crowsnest                         x gone
`-- cn-c                          . idle    c ~
    |-- c-surfaces                x gone     ~
    `-- c-traversal               x gone     ~
```

A parent that has exited stays in the picture (`x gone`) so its children stay a fleet rather than becoming unrelated roots.

`crowsnest report` draws the same forest as **inline SVG**, laid out in Python — no graph library, no script, nothing fetched, which is what lets the page keep its offline promise. Sessions that started nobody and were started by nobody are left out (the roster above is already that list), a parent’s childless children collapse once there are more than a handful — **the ones that need you kept, the rest summarised as “7 more · 7 idle”** — and the figure is drawn at a fixed size so its labels are 12px whatever the screen, scrolling sideways inside its own box rather than shrinking.

Recording only works forwards. For a machine that has been running sessions since before this shipped, `crowsnest lineage --backfill` recovers what it can, once, by scanning every transcript for the `crowsnest spawn` commands that created today’s sessions, and writes what it finds into `lineage.jsonl` so the cheap reader has it from then on. That is *inference* — the command may have failed — so those edges are marked `~` wherever they are shown, and a recorded edge is never overwritten by a guessed one. A *mention* is not a spawn: the command has to be the head of a shell segment, so grepping for the phrase or writing a commit message about it does not invent a parent. `--dry-run` says what it would add and writes nothing.

## What relates to what

A roster is a list and the spawn forest is a tree. The questions a large fleet raises are about relations between things of several kinds: which sessions wait on you and what hangs off them, who messaged whom, which of these forty work on the same repository.

```default
crowsnest relations                    # how many nodes and links of each kind
crowsnest relations --json             # the whole document
crowsnest relations --page map.html    # one self-contained page: an inbox, a map, a board
```

The document is a typed graph in the plain nodes-and-links shape. **Nodes**: you, each session, its machine, its folder, the folder’s repository, and the issues, pull requests and pages its words refer to. **Links** are read from what is already recorded: who waits on you (triage), who started whom (the spawn record), who messaged whom (the event log for `crowsnest tell`, the two transcripts for Claude Code’s own `SendMessage`) and what you asked of a session (the event log), which other repositories a session edited or committed in (its transcript), where each session works, what it mentions. Every link says how it is known: `recorded`, `observed`, or `inferred`.

**Rules derive the relations nobody recorded**, and a rule is data: a path of link types to walk. *Works in*, then *in repository*, is *works on*; *works on*, then *works on* backwards, is *shares a repository with*; *started* walked more than once is *descends from*. A derived link lists the nodes it went through, so you can ask why it is there. A node shared by more than a dozen others is reported as a hub rather than expanded into pairs.

It opens on the inbox: what your sessions ask of you, decisions first, and (when `crowsnest publish` sends it beside a report that lists your questions) the answers to your own questions that you have not read, with the counts on the filter chips over the list. The map opens on an overview: every live session as a mark, boxed by what it works on, coloured by whether it needs you, is working, or is done. On a phone the page is an ordinary scrolling page and the map is a picture inside it: a swipe that starts on the map scrolls the page, a tap on a mark opens it, and *Expand* gives the map the whole screen and the gestures until you go back. In a wide window the page fits the window and the map takes gestures directly. The page’s design contract is `DESIGN.md`. Six more views answer one question each (who waits on you, which sessions share a place, who started whom, who messaged whom, what clusters around what, and what surrounds any one node), and the inbox and the board list the same sessions for a small screen or a screen reader. It is one file that fetches nothing from anywhere else. The control showing the snapshot’s time asks the page’s own address whether a newer copy exists: it loads one when there is, and says so plainly when there is not (when the one shown was published, and how often a new one arrives).

When `crowsnest publish` has a console store (`console` in `[publish]`), the page also has **Approvals**, first in its bar: the messages the courier holds until you say yes, one card each with its exact text, Approve and Decline, and beside the name a count of how many wait. It is read from the store while the page is open, so the count is of this moment and not of the last snapshot; when the store cannot be read the count says so instead of reading as none. A link to one of them is the page’s address followed by `#approvals/<intent id>`, and a link whose message no longer waits says what became of it.

The page has one search box (the icon in its bar; Ctrl/Cmd+K or `/` with a keyboard) over everything it holds: sessions, what they ask, your unread answers, approvals, repositories and folders, issues and pages. It matches an id or the start of one, a name, or the words of what was said; lists what waits on you first, then the newest; and takes `2h`, `3d`, `today` or `yesterday` as a time. It runs in the page and asks nothing of anyone.

For a search across tools, `crowsnest.records:records` yields the same items as records for a retrieval index (one per session and per approval, waiting or settled: `id`, `text`, `kind`, `short_id`, `title`, `session`, `project`, `time`, `state`, and the `link` that opens the item on your page); register it with your index by name, as you would any package’s records. It reads what is on this machine, asks nothing of a model, and writes nothing.

To have it sent beside the report on the same schedule, and to choose what it opens on (the page names your sessions and their folders and quotes what they asked and what they answered you, sanitised as the report is, so send it only where you alone can read it: behind your own login or in a private folder, never a public bucket):

```toml
[relations]
to = "me@myserver:/srv/crowsnest/relations.html"   # or a local path; empty: not sent
entry = "inbox"        # what the page opens on: inbox (what waits on you; the default), map or board
# command = ["aws", "s3", "cp", "{page}", "s3://my-private-bucket/relations.html"]   # instead of `to`: any command that takes the file; name another file than the report's, or it replaces it
questions_page = "/all/#questions"   # where the full record of your questions is, linked from the inbox
since = "7d"           # how far back messages are read

[relations.nav]        # links the page shows to your other pages
"Every session" = "/crowsnest/all/"
```

**One inbox for several machines.** Each machine publishes a page of its own sessions, so what waits on you on the laptop is not on the server’s page. To have both on the page you open first, let each machine send its inbox and let the one that renders that page read them:

```toml
# on the laptop
[relations]
share = "me@myserver:/srv/crowsnest-inboxes/"   # `crowsnest publish` writes laptop.json there
machine = "laptop"                              # the name shown; default: the host name

# on the server
[relations]
to = "/srv/crowsnest/relations.html"
inboxes = "/srv/crowsnest-inboxes"              # list what the files in there hold, too
```

The inbox then holds the asks and unread answers of all of them, the counts cover them all, and every row says which machine it is from. A machine that has not been heard from in three of its usual intervals (at least ten minutes) keeps its rows and is named above the list, with when it was last heard from; so is one whose file cannot be read. To take a machine off the page, remove its file. A label you set on another machine’s row (Archive, Saved) is kept in the record of the machine that rendered the page. The file says what that machine’s own inbox says, sanitised the same way, and of the sessions that do not wait only the ids of those you asked something, each with how many questions and unread answers it has, so that a machine whose Claude home is also synced here is counted once: keep the folder where only you can read it, and never inside a folder a web server hands out. Both keys are empty by default: nothing is sent and nothing is read.

The map is drawn by [Cytoscape.js](https://js.cytoscape.org) 3.35.0 (MIT, with the MIT-licensed Thenable and bezier-easing it bundles), shipped in the package as `crowsnest/data/relations/cytoscape.min.js` beside its licence and inlined into the page with its notice.

From Python, `crowsnest.tools.relations()` returns the document and `crowsnest.relations.relations(rows, sources=..., rules=..., interest=...)` builds one from rows you already have. `sources` are the readers (add one for something crowsnest does not own by passing it), `rules` the derivations, and `interest` the score that decides what a view shows first.

## Several accounts and machines in one roster

Reading crosses accounts and machines; messaging does not, so a crowsnest session operates the fleet of its own account and machine and can *read* all the others. What it spawns lands on its own account too: `crowsnest spawn` starts the new session the way this one runs — same account (its `CLAUDE_CONFIG_DIR`, stated absolutely on the command line, because a `tmux` server hands a new session *its* environment rather than the client’s) and same `claude` binary (`$CLAUDE_CODE_EXECPATH`, not whatever a login shell’s `PATH` resolves) — so a second-account crowsnest never opens sessions under the default account by mistake, and `ANTHROPIC_API_KEY` is dropped so the child signs in as its account, not as an API bill. `--profile NAME` starts one on another account, `--home DIR` spells that home out, and `$CROWSNEST_PROFILE` is that choice made once. List the homes once:

```toml
# ~/.config/crowsnest/config.toml
[[homes]]
name = "main"
path = "~/.claude"

[[homes]]
name = "work"
path = "~/.claude-work"          # a second account on this machine
link_scheme = "x-safari-https"   # its session links open in Safari, signed in to it

[[homes]]
name = "server"
path = "~/.cache/xa/remotes/server"   # a copy synced down with `xa sync`
remote = true                         # its pids are not ours: alive while fresh
```

With `--json` each row has `add_dirs`, the folders `crowsnest spawn` started the session with beside its `cwd`: `[]` for none, `null` when nobody recorded it. For a session of a copied home, copy that machine’s `~/.local/share/crowsnest/lineage.jsonl` to `crowsnest/lineage.jsonl` inside the copy; without it the row says `null`.

Every report row links to the session on claude.ai when it runs with Remote Control, and otherwise shows the `crowsnest open` command that reaches it. The spawn tree’s list does the same for every session it names. Rows also link to the session’s repository, and to the issues and pull requests it mentioned. Then `crowsnest --all-homes` prints every home with a column saying which — which is also how a session spawned with `--profile` shows up, on the account it actually runs on — `crowsnest show name@home --all-homes` picks one when a name exists in two, and `crowsnest watch --all-homes` streams events from all of them, each tagged `name@home`.

A home’s `link_scheme` (default `https`) is the scheme its session links are printed with by `crowsnest link`, `crowsnest --links`, `spawn` and `revive`, so a link opens in the browser signed in to that account; with `--json` the roster keeps the `https` link as `session_url` and adds the printed one as `session_link`, and `crowsnest link` has them as `url` and `link`. `crowsnest link NAME --md` and `crowsnest --links --md` print `[name](link)`, to paste as it is. Report pages keep `https` links. A `link_scheme` that is not a URL scheme is warned about and read as `https`.

A profile name is resolved against the `[[homes]]` names above first, then against a `claude-profile dir <name>` command on your `PATH` if you keep one; a name neither knows is an error, never a quiet fall back to the default account, and a home marked `remote` is refused — those are another machine’s, read-only.

### Changing one setting without opening the file

```bash
crowsnest config get guard.swap_above_gb            # what the running code sees; exit 1 when unset
crowsnest config set guard.swap_above_gb 8          # adds the line under [guard]
crowsnest config set guard.swap_above_gb 12 --replace
crowsnest config unset guard.swap_above_gb
```

`set` and `unset` change one line and keep your comments and layout. The edited file must pass the same settings reader the code uses before it replaces the old one (an unknown key or a bad value is refused and the file stays as it was); the write is atomic and the old file is kept as `config.toml.bak`. A key already set is refused without `--replace`, and setting the value it already has does nothing, so a runbook step can run twice. `--dry-run` prints the diff. The VALUE is read as TOML (`8`, `true`, `["a", "b"]`), else as text; quote text that would read as another type (`'"8"'`). Only alert thresholds, schedules and display settings are written freely (`crowsnest.configset.SAFE`: the guard’s alert thresholds and `beacon`, the attention hours…). Every other key (the courier’s sources, keys and delivery, `[trust]`, where a page or a beacon is sent, what `publish` runs, the guard’s `reap`, `protect` and spawn gate, `spawn_model`, and any key added later) is written only when you type the command at a terminal and confirm the diff, never from inside a Claude Code session; otherwise it exits 77 and changes nothing. That keeps the verb from widening what one session may do to another; it is not a lock, since the file itself stays yours to edit. `--dry-run --json` says whether a key is `protected`, and a refusal says why no one was asked. One backup is kept: the next change overwrites `config.toml.bak`. `config get` takes a key as the file spells it or as its settings field (`guard.min_available` or `guard.min_available_mb`), and reads the top-level keys too.

### Which `claude` gets started

By default, the one this session runs (`$CLAUDE_CODE_EXECPATH`) — so a spawned session is the same build, signed in the same way, even mid-upgrade. Say otherwise when your Claude Code is not the `claude` a login shell finds first:

```bash
export CROWSNEST_CLAUDE_BIN=/opt/claude-next     # this shell
```

```toml
# ~/.config/crowsnest/config.toml — once and for all.
# Above the first [[homes]]: TOML gives every key after a table header to that
# table, so a claude_bin at the bottom of the file belongs to the last home and
# does nothing. crowsnest refuses that arrangement rather than ignoring it.
claude_bin = "claude-next"
```

and `--binary PATH` names one for a single spawn. `--binary` is handed to the spawner **verbatim and unchecked**, because a spawner may run the line on another machine where this one’s `PATH` means nothing — so an absolute path or a name only the target resolves both survive it. The corollary is that `--binary claude` means *the bare name*, which a local spawner then resolves through the settings above; to force the plain one, say `--binary "$(which claude)"`.

The two persistent settings are checked, because they are claims about *this* machine: `$CROWSNEST_CLAUDE_BIN` first, then `claude_bin`, then the inherited binary.

Either has to be something that can actually be executed — a script on your `PATH` or an absolute path (a relative path is refused in the config file, which is read from every directory). **A shell alias is not.** Aliases exist only inside an interactive shell, and a session is started by `tmux` or a bare subprocess, neither of which reads your startup files; naming one is refused with an error that says so, rather than opening a terminal that prints `command not found` and closes. If you have an alias you want to reuse, make it a two-line script instead.

Before you do: a wrapper whose whole job is `env -u ANTHROPIC_API_KEY` has nothing to add, because `crowsnest spawn` already drops that variable. Nor does one that only adds `--dangerously-skip-permissions`: the permission mode is a setting of its own.

### Which model a spawned session starts on

The model `--model` names. Left out, `spawn_model` from the config file, else `sonnet`: an unstated model used to inherit the account’s default, which on some machines is the most expensive one (#160). `--model ""` (or `spawn_model = ""`) passes no `--model`, so the account’s settings decide again. The confirmation row echoes the model, and the roster shows each local session’s model in a column, with `*` marking one inherited from the account’s settings.

```toml
spawn_model = "sonnet"   # or "haiku", "opus", ...; "" = the account's default
```

### A memory limit for each session (Linux)

`crowsnest spawn NAME --memory-max 8G` holds a session and everything it starts to that much memory. At the limit the kernel stops the largest process inside, which is the test that ran away: the session carries on, and nothing else on the machine pays for it. (Where many small processes fill the limit together, the largest can be Claude Code itself, and the session ends; with `crowsnest guard tick` running, what the session started goes first. That is strong for a session at work and weak for an idle one, which is already near the top of the order.) `crowsnest show NAME` says how much of its limit a session uses, and `crowsnest schedule add --memory-max 8G` holds each scheduled run to one. In the config file it applies to every spawn, resumes included:

```toml
spawn_memory_max = "8G"   # off when left out; "" = no limit
```

A limited session’s own spawns get its limit, and a resumed session keeps the one it was started with. The limit is a systemd scope in `crowsnest.slice`, tried before each spawn: a machine where it would not hold (macOS, no systemd or one older than 254, a user manager that may not limit memory) refuses the spawn and says why. `systemctl set-property crowsnest.slice MemoryMax=24G` caps all such sessions together. What a tmux server or systemd starts on a session’s behalf is outside its limit.

### Which permission mode a spawned session starts in

By default, the mode of the session that spawned it. A session started with `--dangerously-skip-permissions` spawns sessions that skip permissions too, and one in a normal mode spawns them in that mode. Crowsnest reads that mode off the spawning session’s command line. A spawn from *outside* any session (a watchdog’s cron job, your shell) has no spawning session, so it takes `spawn_permission_mode` from the config file, and falls back to Claude Code’s own default when that is unset:

```toml
spawn_permission_mode = "bypass"   # or "acceptEdits", "plan", "auto", ...; "" = Claude Code's default
```

`--permission-mode MODE` on `crowsnest spawn` (or `permission_mode=` in Python) overrides both for one spawn. `bypass` is emitted as `--dangerously-skip-permissions`, which Claude Code refuses as root unless `IS_SANDBOX=1` is set (#101). So as root crowsnest passes it only where it will work: `IS_SANDBOX=1` is in the environment of the spawn (crowsnest hands it on to the new session), or the config file says `root_bypass_ok = true`, for a `claude_bin` launcher that sets the variable itself (#161). Anywhere else an explicit `--permission-mode bypass` is refused, and an inherited or configured one is dropped with a warning naming these two fixes. An unknown mode name is refused before anything starts.

### Folders a spawn trusts by itself (#559)

A spawn or revive into a folder the account has never trusted is refused, because the new session would stop at Claude Code’s trust dialog. `--trust` records the trust instead. The dialog exists because a folder’s own `.claude` settings, hooks and MCP servers run code. That is a real risk for other people’s repositories and for downloaded data, and none for your own repositories.

So you can name where your own repositories live:

```toml
[trust]
roots = ["~/projects"]                  # default []: OFF
exclude = ["forks", "_tmp", "misc"]     # the default; paths relative to each root
owners = ["me", "my-org"]               # default: the rendered owners table
```

Under a root, a spawn or revive (and so the watchdog and `revive-killed`) records the trust as `--trust` does, but only for a folder that passes every one of these:

- it is under no `exclude` path (letter case ignored);
- it is inside a git working tree under that root, and is either that tree’s root or a folder holding files the tree tracks (a downloaded folder dropped inside a repository is not the repository’s);
- that tree has an `origin`, and every one of its remotes (a fork’s `upstream` too) is a GitHub repository of one of `owners`.

A folder with no origin, or one outside GitHub, is never trusted this way. Without `--trust`, a spawn answers only the trust dialog for its folder, and the add-directory dialog when every added folder is trusted this way. It never answers the external-imports dialog, and no spawn ever approves an MCP server. A root that holds the home folder, or one every user can write to, is refused. A malformed `[trust]` table is a warning, and spawns behave as if it were off. The default `owners` are read from the owners table rendered at `$PRIV_OWNERS` (else `~/.config/priv/owners.json`): every owner whose `merge` kind is not `no`. Without that file and without the key, nothing is trusted.

**It is off by default, and only you turn it on, in your own config file: an agent never edits that line.**

`crowsnest trust --audit` is read-only. For each local account, it lists the git working trees under the roots that the account has not trusted, each with whether the setting would trust it and why not. Pass roots (`crowsnest trust --audit ~/projects`) and `--owners a,b` to look before turning it on.

## Landing in order across repositories

A change in one repository can need a change in another (an app calls what its library is gaining), and git cannot see it. The change says so in its description, one line per change it needs, as Zuul does:

```default
Depends-On: owner/lib#12
```

With `crowsnest init --hooks`, `PreToolUse` hooks run before every `gh pr merge`, every `gh api` merge and every merge through the GitHub connector, and refuse the merge while a declared change has not landed on its default branch, or has landed and is not yet in a release of a repository that tags its releases (a consumer that installs from a registry sees nothing before that). A `Depends-On` line that cannot be read refuses too. The refusal says what the change waits on and how to wait: `mergeset depends owner/app#5 --wait 1800`. A PR that declares nothing costs one GraphQL call and passes. A merge the hooks cannot see (one inside a script or a landing tool that calls `gh` itself) has to ask `mergeset depends` on its own. The reading and the state are mergeset’s (the `integrate` extra); `[depends_on] enabled = false` in the config file turns it off on a machine.

`crowsnest changeset show REF` reads those lines both ways, from REF through what it needs and what needs it, and prints the changes in landing order with any error of the set (a cycle, a change that is closed without landing, two open changes of one repository that do not stack). It also names, under `ignored`, the changes a search found mentioning the set that were left out because their author or repository is not trusted, so a set cannot look complete while one that needs it was ignored. `crowsnest changeset validate REF` tests the set together before any of it lands: it installs every open change’s head into one fresh environment, each consumer against the others’ heads rather than their releases, and runs the gate of each change that needs another (`[changeset.gates] "owner/name"`, else pytest). **It runs code, so it reaches only so far**: only changes under the trusted owners (the asking change’s, the `[lander]` repositories’, `[changeset] owners`), by an owner, member or collaborator, are installed; a set with an error is never run; the install and each gate get a temporary `HOME` and no provider keys. The verdict is kept per plan (what is installed at which commit, and each gate), and `--again` runs it anyway. Python repositories only. It exits 1 on `fail` and 2 on `environment` (an error of the set, or a clone that failed: nobody’s change).

## A lander per busy repository, and a cadence for deploys

Where many sessions land in parallel lanes of one repository, each lane merging the base back in and gating on its own wastes most of the work. A **standing lander** does it once for many. A session whose change is ready runs `crowsnest land` (its PR, or `crowsnest land 12 13` for a stack) and stops: it does not merge. A timer runs `crowsnest lander tick`, which takes up to `batch` handed-off changes, oldest first and stacks whole, sets aside drafts and changes whose `Depends-On` changes are not in yet, and validates them merged together, once, with [mergeset](https://github.com/i2mint/mergeset): the base is checked first (skipped when its tree is the one the previous batch gated), and only a failure is searched, narrowed to the failing tests when `narrow` is set. The best set mergeset verified then lands in its order, one squash commit per change (a stack bottom-up, each of its pull requests merged in turn, so every one reads as merged; a stack whose child rewrites its parent’s lines, which would conflict that way, as one squash of its tip with its lower changes closed with a pointer); before the first merge every intermediate tree is computed, before each one the default branch, the switch and the PRs are read again, and after each one the default branch must have moved by exactly that commit to exactly that tree, or the lander stops. Each change gets one reply, on the PR and in the session that handed it off: **Landed**, or **Sent back, because** it does not merge, fails alone on a checked base, fails with a change that landed, or the forge refused it. A change the budget left undecided stays queued. A red default branch blames nobody, and a ready change that turns it green lands.

```toml
[lander."me/busy-app"]
checkout = "~/src/busy-app"            # a clone; worktrees are made off it
validate = "npm ci && npm run gate"    # the full gate, run once per batch
narrow = "npx vitest run {files}"      # optional: rerun only what failed
batch = 4                              # about 1/sqrt(p): 4 at a 6-10% failure rate
```

When a batch fails, mergeset searches for the change that breaks it. If a ready change outside the batch edits the test that failed, that change is gated and landed first: it is probably the fix. And where one gate run takes longer than the tick’s interval, a part of the batch that passed lands at once, and the search goes on at the next tick on top of it, starting with half of what failed. A change is sent back only for a failure on the default branch as it is then.

A gate that fails because the machine did (a full disk, no memory, a lost test worker, and no other error in the log) is no verdict on the code: the tick reports what it waits on, and neither the default branch nor a change is blamed, for up to three ticks in a row. Where the system’s temporary folder is held in memory, a gate run gets one on disk instead, under `/var/tmp`, emptied before and after each run (`tmpdir` names another, used as it is), and no run starts with less than `min_free_gb` (1) free on the disk.

Whether a repository lands through the lander is a variable on the repository itself, so every machine reads the same answer: `crowsnest lander on me/busy-app`, and `crowsnest lander off me/busy-app` (which sends every queued change back to land on its own). Every tick also stamps the repository, and a lander silent for three hours counts as absent: sessions are told to land themselves rather than wait for nothing. It pays where changes wait for each other; a repository whose changes land minutes after they open, alone, has nothing to batch.

A **cadence** is the same idea for a command that many sessions owe: a deploy. With `crowsnest cadence on deploy`, a session requests (`crowsnest cadence request deploy <app>`) instead of deploying, and `crowsnest cadence tick deploy` runs the configured command once per window for everything requested: `command` for one item, `command_all` for several. It runs the same command a session would, so the deploy’s own lock, lockfile and rollback are unchanged. A failed run is retried once a window a few times, then held, with one push notice, until a newer request or `tick --now`; a run past its timeout is ended with its whole process group.

```toml
[cadence.deploy]
command = "cd ~/src/platform && git pull --ff-only && python deploy.py cmd-deploy --force --app {item}"
command_all = "cd ~/src/platform && git pull --ff-only && python deploy.py cmd-deploy --force"
window_minutes = 30
```

Every lander and cadence writes one status document per tick, and `crowsnest queue` prints one line each: its state, what it waits on, its counts, and STOPPED when its last tick is more than three intervals old.

## Sessions on a calendar, and watches that outlive a session

A session that should start on a schedule is a [whenthen](https://github.com/thorwhalen/whenthen) job that runs `crowsnest spawn`. `crowsnest schedule add NAME --cwd DIR --every 1w --prompt "..."` (or `--cron`, `--prompt-file`, the prompt on stdin) creates it; `schedule ls` lists each with its last run, the session that run started and the run live now, and `schedule rm NAME` stops it. A run is named `NAME-YYYYMMDD-HHMM`. None starts while an earlier run is busy, running a shell or waiting, or while two are open (`--max-live N` raises that for one schedule; `--close-finished` has each run first close the earlier ones that said they can be archived, once `crowsnest close --archivable`’s checks agree), and the machine’s session cap still applies. What a run cannot inherit is decided when you add the schedule and written into it: the account (`--home` or `--profile`, else this one) and the permission mode (else the one `spawn` would pick here); an untrusted `--cwd` is refused then. A schedule starts an agent unattended, so `--confirmed-by WHO` records who asked for it, and `-d` first prints what would be created.

`crowsnest standing add SESSION --every 30m --text "..."` keeps a standing watch: whenthen tells the session the text every period, as `crowsnest tell SESSION --exact --busy-ok`. Use it for anything that must outlive the session’s memory (a compaction loses a session’s own timers, and recurring ones expire after seven days). A tick refused because the session waits on its person (nothing was sent) is tried again twice within the period. Any other failure is not, since the message may already have gone. It follows the session’s name, so a revived lookout keeps its watch; `standing ls` lists them, overdue first, and `standing rm NAME` stops one. Both kinds of job run the `crowsnest` that will still be there next month: one on the `PATH` or in `~/.local/bin` before one in a worktree, a virtual environment or the temporary folder, and `add` warns when there is no other, or when that is not the `crowsnest` you are running. whenthen reports a job after three failed runs in a row (a refused tick and its retries count as one) to the command set once with `whenthen on-failure`; `add` says so when none is set. The roster marks a session whose watch is overdue `[watch late: NAME]`. After a compaction, `crowsnest hook compacted` (a `SessionStart` hook on `compact`, which `crowsnest init --hooks` adds) tells the session its watches and reminds it that its own timers may be gone. A session with no watches is told nothing.

## Keeping a machine inside its memory

Each Claude Code session takes roughly 250 to 330 MB. On a small server, two dozen of them fill RAM and swap, and the kernel’s OOM killer starts taking sessions, the lookout among them (#171). `crowsnest guard` does three things about that, all set in the config file’s `[guard]` table:

- **A spawn gate.** `crowsnest spawn` refuses (exit 75) when the machine already runs its cap of sessions, or when one more would leave `MemAvailable` below `min_available`. The cap is `max_sessions`, or else it is derived from memory: (MemTotal − `reserve` − `min_available`) / `session_mb`, which comes to 12 on a 7.6 GB server. A name in `protect` (the lookout) is never refused. Where there is no `/proc/meminfo` (macOS), only a configured `max_sessions` applies.
- **A reaper.** `crowsnest reap` lists every session as *close* or *keep*, and gives the reasons for each keep. It closes a session only when all of the following hold, and only with `--apply`. Each close is re-checked first, sent as SIGTERM (never SIGKILL), and logged with its `claude --resume` line:
  - it is not protected, not the caller, and not the parent of a live session;
  - it is idle (not busy, waiting or running a shell), and has been for `idle_hours`;
  - its ledger says it is done (triage’s *safe to close*);
  - nothing it touched is unlanded. That means no uncommitted or untracked change, no merge or rebase in progress, and no commit, branch or stash of its own that is not merged into a remote’s default branch (pushed is not landed). It looks in every checkout the session or its subagents named, by `cwd`, by an edit’s path or by a path in a shell command (a relative one read from the folder the command ran in), and in any other worktree of those repositories that moved during the session;
  - its ledger’s all-clear is newer than the last thing it was asked.
- **Closing by name** (#193). Most ledgers never say “done”, so the reaper alone closes little. `crowsnest close --finished` closes nothing: it sorts every session that passes the reaper’s other checks into *finished* (its ledger says done) and *review* (its ledger says nothing; shown with the opening and end of its last reply), lists apart those whose last message asks you something (kept until you answer), and prints the `crowsnest close -- <ids>` line for the finished ones, carrying the homes it read: `--all-homes`, `--home X` when it was given one, or `--home <its own home>` when a session ran it with neither (by id: by the time someone answers, a name may belong to a new session). `crowsnest close NAME...` then closes exactly those sessions (whole names or ids, never a prefix). Run from a shell or a timer, `reap`, `close` and `close --finished` cover every local home; run by a Claude Code session, they cover that session’s own account unless given `--all-homes` (or `--home`), and their first line says which (#181). Under the lists it shows what a listed session may still have to do: an issue it claimed or said it closes that is still open, and, when `[closeout] deploy_records` names your deploy records, a landed change that no deploy holds yet. That part is only shown: no list and no command depends on it, and `[closeout] enabled = false` hides it. Naming a session stands in for the idle-age and ledger checks and nothing else: a protected session, the caller, a parent of a live session, one that is busy, waiting or running a shell, and one with unlanded work are still kept. It is not capped by `max_closes`, `--dry-run` only plans, and every close is logged like a reap’s, with a resume line that always states the session’s account home (`CLAUDE_CONFIG_DIR`), so it works whatever account the terminal runs. One close that fails never stops the others. When a session in another account’s home has just been starting or closing sessions there, the answer names it (“home iq has a session acting on its sessions: …”), so you can ask it before closing any of them.
- **What one session told you.** `crowsnest told parser` lists what a session said to you in the last 48 hours, newest first (`--hours`), split into its own words, what a lookout relayed, its write-back and its recap. The asks come first, each once however often it was repeated: “Waits on you since 09:15 (asked 4 times)”, with the reply or the command to paste. An ask ends only on plain evidence: you typed its reply and nothing else, here or in another session, or it asked for an issue to be reviewed or decided and that issue was closed since. An open ask stays listed however old it is. Everything else reads “may still wait”: the reading is by rules and can miss an ask, so it never says that nothing waits on you. `--only asks`, `answers`, `recaps` or `write-backs` keeps one kind, `--here` skips the other sessions, `--json` gives the record.
- **Recent sessions** (#514). With `recent_days = 30` in `[guard]` (default `0`: off), every session the reaper or `close` ends is first recorded under the data folder’s `recent/`: its name, folder, repository, what its ledger says it did and left open and the files it touched (only when the ledger names that session last: a new session inherits a ledger by name), its resume line and its claude.ai link. It never holds transcript text, not even the ledger’s last reply. The record is written after the close’s resume line is logged, and records older than the window go once per run. `crowsnest recent csv parser` lists the closed sessions holding those words, most first (no words: the window, newest first; `--days`, `--json`): read it before searching every transcript. A record that cannot be written never stops a close; the close’s log line says so.
- **Sessions waiting on something that has closed** (#215). `crowsnest after-close` lists what this machine’s live sessions wait on (the issues and pull requests their ledgers name under `open questions`, or in a `state` that says *blocked* or *waiting*) and what each is now. Alone it tells nobody. `crowsnest after-close --tell` tells each idle session once, in one message, about what closed since an earlier `--tell` run saw it open; a busy session is told by a later run. The message holds the references and the session’s own ledger line, never an issue’s title or comments; `ol unblocks <ref>` says what a close freed. A session that ended while it waited is listed as `brief` for up to two weeks, and `crowsnest after-close --briefs` prints a text somebody can take its work up from; nothing is started. It is off until you run it, or add `crowsnest after-close --tell` to your scheduler.
- **Sessions waiting for an answer in a comment** (#628). `crowsnest after-comment` lists the live sessions whose ledgers name an issue or pull request where they ask something, and which of those got a comment since the last look at the session, or since it ended its turn. `crowsnest after-comment --tell` wakes each idle session once with the links; a busy one is told by a later run, and one issue wakes a session at most three times a day and twelve in all. A comment wakes and never authorises: it does not show who wrote it, and the message says so. A pull request’s review counts as a comment, whether it approves, asks for changes or only comments on lines. Claims, bots, people outside the repository, and comments whose id is already in the session’s transcript wake nobody. Off until you run it or schedule it, for example every five minutes (about two GitHub requests per repository waited on).
- **What sessions left behind** (#518). `crowsnest memory --orphans` lists the processes a session left running after it exited: adopted by init or launchd, still carrying the `CLAUDE_PID` of a session that is gone. Each line gives the process’s size (its whole tree) and the session’s name when the recent-sessions record has it. Never listed: Claude Code itself (a versioned install, or node running it), a terminal multiplexer server such as tmux, and any process with a live session below it (#547). The last line is one command for you to run or not, `crowsnest memory --orphans --kill PIDS`, naming each orphan’s whole tree. Each pid in it carries its session and its start time (`60:0e4a606e.tpqcbn`). When you run the line, it lists the orphans again and sends SIGTERM only to a pid that is still among them as the same process. It reads the start time once more just before the signal. A pid reused in the meantime, even by the same session’s other leftover, is kept and named. Where a start time cannot be read, the session alone is checked. Nothing is killed until you run it, since a dev server that outlived its session may be wanted. `--json` gives the full list.
- **OOM tiers.** On Linux, every session’s process tree gets an `oom_score_adj` matching its state: protected −300, busy 300, waiting 500, idle 800. When memory does run out, the kernel takes an idle worker first and the lookout last. What a session under a memory limit started ranks above that session (650 for a busy one, 850 for a waiting one, 899 for an idle one), so it also goes before other sessions at rest.

`crowsnest guard tick` runs the OOM pass and then the reaper, in the mode `reap` names: `report` (the default, which only plans), `apply`, or `off`. A systemd timer runs it every five minutes:

```bash
crowsnest guard units --to /etc/systemd/system
systemctl daemon-reload && systemctl enable --now crowsnest-guard.timer
journalctl -u crowsnest-guard -n 40     # what it would close, and why it keeps the rest
```

On a Mac, where there is no systemd, whenthen runs it instead (#381): `crowsnest guard schedule -d` shows the job, then `crowsnest guard schedule --confirmed-by <who asked>` adds it. Because a tick in `apply` mode ends sessions, the job needs to say who asked for it. `whenthen runs crowsnest-guard` lists its runs, and `whenthen rm crowsnest-guard` stops it. One runner is enough: `guard schedule` refuses beside an active systemd timer and `guard units` beside a whenthen job, and should both run anyway (a `crowsnest-guard` job added by hand, say), each runner’s tick says so in its output and in `last.json` (the timer’s asks whenthen, whenthen’s asks systemd; a tick you run by hand says nothing), and the guard’s `notify` topic gets one push for it.

```toml
[guard]
protect = ["cn-tw"]          # the lookout: never gated, never reaped, OOM tier "protected"
min_available = "1.5G"
reap = "report"              # "apply" once you have read a few reports
notify = "https://ntfy.sh/<topic>"   # closes, and a lookout's new link, are pushed here
```

**The resource guard (#381).** With `resources = true` in `[guard]`, each tick also reads the machine’s load, memory and disk, with the Claude sessions’ share of each, and the agents’ recycle bin. It takes about a second: one `ps`, the disk, the bin. The disk is given two ways: **free** (what `df` shows, and what a program can count on) and **free with purgeable space** (what Finder shows, which adds the local snapshots and caches macOS frees on demand). On a full Mac they can differ by more than 100 GB, and only the first is certain. When a figure crosses its threshold, you get one push naming every crossed figure. It names the busiest processes for a load alert and, for a disk alert, the bin, the snapshots, what is purgeable and the largest folders under `scratch_roots`. A figure is pushed again only after it has cleared and crossed anew, and at most every `alert_every_hours`. On a disk so full that the guard cannot keep its own state, it says so in one push per `alert_every_hours`, and closes nothing until it can. The guard also watches this machine’s landers and cadences (`crowsnest queue`): one that stops ticking without being switched off (no tick for three of its intervals, as when its gate crawls under a high load) is a crossing too, pushed once and shown on the page. `watch_queues = false` turns that off. The page also names the **biggest writers**: the bytes each process wrote since the last tick and over the last `writers_window_hours` (3), with how much free space and swap changed in that time. These counts come from the system itself (`proc_pid_rusage` on macOS, `/proc/<pid>/io` on Linux), so the guard walks no folders to get them. A disk push carries the same line. A process rewriting one file is named without growing anything; the free-space change says what grew.

The tick closes only what the reaper itself calls safe (`reap = "apply"`, at most `max_closes`). That pass reads git for every idle session, which took minutes of CPU for 85 sessions, so with the resource guard on it runs at most once every `propose_every_hours`, never every tick. It is put off while the load is over its threshold, unless it is twice overdue. It runs early when a memory, swap or disk alert is pushed, at most every quarter of that interval. `propose_every_hours = 0`, or `reap = "off"`, runs no pass. Everything else becomes **one proposal**, a single command line for you, in the push and on the page. It closes the finished sessions the reaper left (over `max_closes`), the ones that said they can be archived, and the ones idle `propose_idle_days` or more whose ledger says nothing. Between passes, a session that has done anything since the pass (its status changed) or is gone drops out of the line, so the line never names a session that went back to work. `crowsnest close` checks each again when you run it, and a closed session can be resumed. It never proposes emptying the agents’ bin: a scheduled `agent-trash trim` deletes what has expired, and you get an alert only when that job has not finished well for `bin_stale_hours` (a day), has never run while the bin holds something, or a bin seen before can no longer be read. `crowsnest guard report` writes the page: the figures, the sessions and processes by memory and CPU, the `claude` processes no live session owns (orphans flagged), what the guard closed and what it proposes. `--to PATH` or `--to HOST:PATH` also sends it there.

```toml
[guard]
resources = true             # off by default: a tick is then what it was
notify = "https://ntfy.sh/<topic>"
reap = "apply"               # close what the reaper calls safe, at most max_closes a pass
load_per_core_above = 4      # the 5-minute load average per core (0 = never)
pressure_below_percent = 10  # memory available (0 = never)
disk_free_below_percent = 5  # free space, not counting purgeable (0 = never)
bin_stale_hours = 24         # the job that clears the agents' bin has not finished well for this long (0 = never)
swap_above_gb = 8            # swap in use (0 = never, the default)
propose_idle_days = 3        # a session idle this long whose ledger says nothing is proposed
beacon = "mac"               # also record memory, swap and disk as beaconry notices (off by default)
beacon_to = "user@host:/srv/beaconry/history"  # and copy them where they are read
```

**Swap.** On macOS, available memory counts what the system can compress, so it can read 80 % while swap is filling and the system warns about memory pressure. `swap_above_gb` is a threshold of its own on swap in use, and it is pushed like the other figures. On macOS swap is read through the `memory` extra; without it the figure is not read and never crosses.

**The beacon.** With `beacon = "<source>"` (the `beacon` extra), each tick hands memory, swap and disk to [beaconry](https://github.com/addaix/beaconry) as three checks. Each check fails exactly when the guard’s own threshold is crossed, so beaconry keeps a notice when one crosses, clears, or is still out at a reminder. Any `beaconry` reader can then answer “what did this machine last say?”. Beaconry only records here, because the guard already pushes each crossing and one crossing should give one push. Every check is beaconry’s *needs-action* level: a crossing is recorded once, reminded with backoff and resolved when it clears, and never repeated every tick as a critical check would be, since an acknowledgement made where the notices are read does not come back. The `guard tick` output and the guard’s page say when the beacon failed or a copy is still owed. The first tick records a “monitoring is live” test notice, so the source is listed before anything crosses. `beacon_to` (a `[user@]host:path` or a folder) is the beaconry history folder of the machine that reads it. The source’s notices are copied there by rsync over ssh: on a tick that recorded one, on the first tick, when the destination changes, and after a copy that failed. Only the history travels. A silence or an acknowledgement made on the reading machine stays there, and the guard’s own push does not read it.

After a reboot, `crowsnest revive-killed` lists every unfinished session whose process is gone (`--status`, by default busy, waiting and shell: what was in flight) and resumes each on the model and effort it last ran on, read from its transcript, through the spawn gate; a machine too full to hold them all stops at its cap, and `--dry-run` only lists. A session the reaper or `crowsnest close` ended on purpose is never counted as killed, however late the registry notices the exit. `--armed` also takes an idle session whose transcript ends with a watcher still armed (a `Monitor`, a subagent sent to the background, or a background command that never reported, such as a lookout’s `crowsnest watch`): it was idle only between events, and the watcher died with it. The list then says what each was watching. `--confirm N` (on `revive` and `revive-killed`, off by default) watches each resumed process for N seconds before saying it resumed. Just after a boot a resumed process can exit seconds after it registered. One that exits is resumed once more, and the output says it took a second try. One that exits again counts as not resumed, and the output says why. `revive` then starts nothing fresh, so the session keeps its link for the next try, and `revive-killed` lists it under failed. A process the registry still lists as live is never started a second time. `--confirm` takes at most 120 seconds.

**Keeping the lookout running (#561).** `crowsnest keep NAME --cwd DIR --prompt-file BRIEF`, from a scheduler every minute or few, is the watchdog: it costs a registry read when the session runs. NAME runs when a live session has the name and its process is a running `claude`, never because a tmux pane of that name exists (a pane whose `claude` exited is not a lookout). When it is not running, `keep` revives it (below), backing off between tries (1, 2, 4… minutes, at most 30, from every try, so a session that comes up and dies at once is not restarted every minute). After 3 tries you get one push; after 8 tries of one outage (counting starts that did not stay up) it stops trying, pushes again, and waits for `crowsnest keep NAME --reset`. One tick at a time per name: a tick that finds another still restarting does nothing. When it is back after a push, you get one more. A machine runs one session of a name, whichever account it is in: with `--home`, while NAME runs in another account, `keep` and `revive` say which one and start nothing, `keep` counts no try and pushes once, and it starts NAME once that one has ended. A leftover tmux session of that name, older than five minutes, with no `claude` process in it, is renamed `NAME-stale-<time>` out of the way, never killed; one with a `claude` in it is never restarted beside. `--off` stops keeping a session you closed on purpose (`--on` resumes), and `--rewatch` also re-arms a running lookout’s watch. While a kept session is not running, the crowsnest page says so at the top, with how many tries and the next one. Its state is one small JSON document per name under the data directory (`keep/`).

Before each restart `keep` asks `claude auth status`, with the binary and the environment the new session will get (a running tmux server’s own login token for a session of its account, not the scheduler’s). When Claude Code says the account is not logged in, nothing is started, one push says so, and the session comes back by itself after `claude auth login`. A login by a long-lived token (`CLAUDE_CODE_OAUTH_TOKEN`) starts the session with a note: Remote Control needs a full claude.ai login, so the Claude app cannot reach it. With `--quiet` only news is printed (a restart, a failure, no login; the same thing at most once an hour), so an empty log means the session is running. What to start can live in the config file, and the scheduler’s line is then `crowsnest keep lookout --quiet`:

```toml
[keep.lookout]
cwd = "~/projects"
prompt_file = "~/.config/crowsnest/lookout.md"
model = "sonnet"
rewatch = true
```

`crowsnest revive NAME --cwd DIR -p BRIEF` is the watchdog’s restart. If the session is live, it does nothing. Otherwise it **resumes** the last session that had that name, which keeps its Remote Control link, so a phone still open on it reconnects instead of facing a dead link. Only when there is nothing recent to resume does it start fresh with the brief, and then it pushes the new link to `notify`. `crowsnest spawn --resume SESSION_ID` does the same resume for one session.

## The ledger: what a session leaves behind

The roster and the transcript both describe *now*. Neither survives a `/clear` in the watching session, and neither says what a session decided or what it is still waiting on you for. So each session gets a small markdown file — `~/.local/share/crowsnest/ledger/<name>.md` — that it writes and a watcher reads:

```markdown
# lookout

state: working
last asked: 2026-09-06T18:12:00+00:00 · fix the widget
last said: 2026-09-06T18:14:22+00:00 · Fixed and merged; PR 12 is green.
open questions:
- squash or rebase for the release?
decisions:
- the ledger lives under ~/.local/share/crowsnest
sessions:
- 5ef2882a-…@main as lookout · first seen 2026-09-06T18:12:03Z

## Notes

Anything at all. Nothing in crowsnest ever rewrites this part.
```

`last asked` and `last said` are mechanical — the `Stop` hook below writes them from the transcript tail, so they are true without anyone deciding anything. `state`, `open questions` and `decisions` are judgements, and only the session whose ledger it is writes those. A write rewrites the named fields and leaves every other byte alone, so a hook and a human can edit the same file minutes apart.

The file is keyed by the session’s *name*, because it is a corpus’s memory: a `/clear`, a restart or `claude -n <same name>` tomorrow brings a new session id and must land in the same file. *Who* wrote it lives inside: the `Stop` hook appends every new session id to `sessions` (with its home and name), once. That makes three things visible that used to be silent: two live sessions sharing a name (`crowsnest ledger` flags it `!!`), two names that map to one file (`cn/xa` and `cn:xa` both become `cn-xa.md`; flagged, and `spawn` refuses the second), and a rename (the old and new ledgers get `renamed to:` / `renamed from:`). `crowsnest ledger <session id or prefix>` finds the ledger a session wrote.

### Reading ledgers from elsewhere

A ledger is written on the machine its session runs on; you may read it on another. Give each machine a `[ledgers]` table and the scheduled `crowsnest publish` pushes its whole ledger folder there each run, newer copy wins, nothing deleted, so no session has to remember to publish its own:

```toml
[ledgers]
mirror = "me@myserver:/srv/ledger-hosts/laptop"     # one folder per machine: equal names never collide
url = "https://example.com/ledgers/laptop/{name}.md" # one ledger's page; {name} is the file stem
page = "https://example.com/ledgers"                 # all of them
```

`crowsnest ledger <name> --link` prints a ledger’s page (the link a worker’s reply names beside the path), `crowsnest ledger --push` pushes now, and `crowsnest ledger --stale` lists the ledgers changed since the last push that worked. The roster and `crowsnest ledger` add one `!!` line when any ledger is more than fifteen minutes late, with the last push’s error.

## A page that stays fresh without a session

The artifact console needs a Claude session awake to courier it. For a page that is simply always current, render and send it on a schedule instead: `crowsnest publish` does both, and cron, launchd or a systemd timer runs it.

**Schedule `crowsnest courier` as a job of its own**, once a minute, never chained after `publish` in the same job: a publish can take minutes, and every message the courier carries would wait behind it. A tick takes seconds and two never overlap (the courier holds a lock on its mirror). On macOS, do not mark the courier’s launchd job `ProcessType = Background`: macOS throttles such a job’s CPU and disk hard, and a tick of a few seconds then takes over a minute. The same goes for the publish job: at background priority on a busy machine, a run that needs about a minute of CPU was seen to take over three hours, and the page it then sent was three hours old on arrival.

**A late page says so, twice.** Every run prints how long it took (`published 1943349 bytes to ... in 2 min`) and leaves a record beside the page it kept (`<data dir>/publish/status.json`: when it started and finished, and the moment its page shows). The publisher cannot report its own lateness, so the courier’s tick does: when the page is more than fifteen minutes old it writes one `page_stale` line into the event log (`the published page shows 07:43 UTC, 3 h 19 min ago; its last run took 3 h 18 min`), and one `page_fresh` line when a run has caught up. `crowsnest watch` shows the first as a `stale` line, which is one of the loud kinds, so a session watching with `--kinds loud` is told; the page itself shows its age where the time is.

Where it goes is yours to say, once, in `~/.config/crowsnest/config.toml`:

```toml
[publish]
to = "~/Sync/crowsnest/index.html"            # a local path, e.g. a synced folder: written atomically
# to = "me@myserver:/srv/crowsnest/index.html"  # host:path: rsync over ssh, never prompting
# command = ["aws", "s3", "cp", "{page}", "s3://my-bucket/crowsnest.html"]   # any other route
```

`--to` on the command line overrides it. Then, for instance with cron, every minute:

```default
* * * * *  crowsnest publish --all-homes
```

The published page carries a small open helper. Every link opens in a new tab. If your accounts are signed in to different browsers, open *Where sessions open* at the foot and say which browser each one uses (kept in that browser only): a link to a session of an account signed in elsewhere is then copied for you to paste there, since a page cannot start another browser. A session without Remote Control has no link, so its `open` is a dashed button that copies its `crowsnest open` command and tells you to turn Remote Control on there (`/remote-control`); once it has a link, the page says so. `crowsnest report --open-helper` adds the same to any page.

The page names your sessions and quotes what they said (sanitised, as every page is), so send it somewhere only you can open: behind your own login, in a private folder, never a public bucket. The last page sent is also kept locally, under crowsnest’s data directory in `publish/index.html`.

**Labels in the Inbox.** An ask or an answer can be archived (out of view, kept under *Archived*), saved, or given a label of your own: swipe the row (a full swipe left archives, right saves; a partial swipe shows the choices), use the row’s menu, or the keys `e`, `s`, `l` and `z` (undo). Nothing is deleted from a session, and an archived item comes back when its session says something new. The menu also copies the row’s text, or a reference an agent can follow, which ends with `crowsnest item <id>`. Labels are kept in your attention record (`ext.labels`), so every device shows them after the next snapshot; a page with no store keeps them in that browser. Until a snapshot carries a label it also waits in the browser (the key `crowsnest.labels.v1`: item id, label ids, a time), and the page says so when a label could not be sent. A label of your own is stored as you typed it and appears in the page’s address and in the snapshot, so it should hold no secret and nothing sensitive about a named person. A deleted item is listed at the end of *Archived* (“Deleted”), where it can be restored. What `crowsnest item` prints, and a copied reference (a session’s name and address), are your own private content: for your terminal or an agent working for you, never for a public issue or commit.

`crowsnest publish --questions` (or `questions = true` in `[publish]`) adds *Your questions*. It lists every question you typed in any session over the last two weeks, including one buried among requests. Each comes with the answer the session gave, a fold holding your whole message and the whole answer, and Seen, Later and Done to keep track of which you have read. Answers you have probably not read come first: an answer after which you typed nothing more in that session. Those after which you did, and those you marked Seen, fold under *probably read*, and the figure counts only the first kind (it is a ranking, never a verdict: an answer can be read without a reply). `crowsnest questions --json` gives each row a `probably_unread` field and the counts a total. `[questions] to = "host:/srv/q/"` also sends the register alone, as a small page (`questions.html`), whose count is the one on the relations page’s inbox (point `[relations] questions_page` at it so the inbox links there). A card opens at half a page: a reply that fits (about 1,800 characters) is shown as it is with its markdown drawn; a longer one as a condensed version of at most 250 words made by the local `claude -p`, labelled `generated`, that must keep every number, link and `code span` of the reply (else the reply’s first half page, labelled `raw`). The source stays one tap away. `[questions] pages = true` (with `pages_to`, a place only you can read, and `pages_href`, the address it is served at) also renders a read-only page of each session that holds an answer you have probably not read, or a question you put off to Later (prompts and replies only, no tool results, credential-shaped text withheld and counted, no script), and each card gets *read at the answer*, a link to that turn. Pages are named `session-<id>.html`, the folder is replaced whole on every run (a page whose questions have left the register is removed; only files with that name are ever deleted at the destination), files are readable by their owner only (the serving process must run as that owner), a shared copy (`plain`) carries no link, and turning `pages` off takes the old pages away. Nothing is rendered while `pages` is off, and `pages_href` must be `https://` or a path of the same site. A card of a session that has exited links to it on claude.ai too (*continue in claude.ai*): the address records no single message, and shows an exited session’s conversation read-only. A question the turn did not answer is flagged. Your prompts are read from the transcripts on this machine and never leave it, except as the page you publish to yourself.

The page opens on a board: one tile per session, which you can group by project, by theme or, when a session on the page started another, by the session that started them. `crowsnest groups --by project` (`theme`, `session`) prints the same groups. Themes are yours to name, in the same file. Each value is a repository as `owner/name`, a bare repository name, a directory glob, or `org:<owner>`, tried in that order:

```toml
[themes]
video = ["acme/player", "encoder", "org:acme-media"]
website = ["web/*"]
```

A session that no value matches is placed by its repository’s owner. Failing that, it takes the theme of the session that started it, then the repository most of its references point at, and otherwise lands in `unthemed`. `crowsnest groups` prints the result.

## The pages, live, as an app on this machine

```bash
pip install 'crowsnest[local]'
crowsnest serve            # http://127.0.0.1:8765/ , then the browser's "Install as app"
```

`crowsnest serve` is one local web app for the fleet’s pages, each made by its own tool when you open it: the relations page at `/`, annals at `/annals/` (its own app, mounted), and the openloops dashboard at `/loops/`. The dashboard asks GitHub and takes about a minute to make, so it is kept a minute and an older copy is shown while a fresh one is made; a first visit says it is on its way and reloads itself. The app carries a web-app manifest and icons, so the browser installs it as a shortcut that opens the relations page. A tool that is not installed answers its page with how to install it.

It listens on `127.0.0.1` only, and answers only a request that names a loopback host: the pages hold your sessions’ words and nothing here asks who is reading, and a web page elsewhere could otherwise point its own name at this port (DNS rebinding) and read them. Its own pages are never kept in the browser’s cache or shown in another site’s frame; annals’ pages keep annals’ own rules. Another `--host` is refused unless you add `--beyond-loopback`; the app then answers that host and the names you give with `--allow-host`, and leaves annals out, since annals refuses to be served open without its own login.

## Being told instead of polling

`crowsnest watch` notices a change within a poll and has to read a transcript to guess why. Claude Code knows both exactly and immediately, and will say so — if you give it a line to say it on:

```jsonc
// ~/.claude/settings.json
"Stop":         [{"hooks": [{"type": "command", "command": "crowsnest hook stop", "async": true}]}],
"Notification": [{"hooks": [{"type": "command", "command": "crowsnest hook notification", "async": true}]}]
```

With those two lines, a turn ending becomes a `stopped` line in `crowsnest watch` carrying the session’s last words, and a permission prompt or a question becomes a `needs-you` line carrying the message — both a poll sooner than the registry could notice, and both with the reason rather than a guess at it. A turn that ends by asking you for something (“For the user: …”, read the way a ledger’s requests are) also becomes an `ask` line, which `--kinds loud` keeps, and a wait is announced once, by whichever of `waiting` and `needs-you` comes first. An ask a session only repeats (“The only thing waiting on you is …”, word for word, with nothing said to the session in between) is told once, and again after six hours; the next line the watch shows (or six hours without one) is followed by a `held` one that says how many repeats it kept back and of which sessions. `crowsnest hook` prints nothing and exits 0 whatever happens; `async` means Claude Code does not wait for it either, so watching costs the watched sessions no wall-clock. Without the hooks installed, `crowsnest watch` is exactly the registry diff it always was. `crowsnest init --hooks` writes all of this for you.

The same hook can push to your phone when a session waits for you (off by default):

```toml
# ~/.config/crowsnest/config.toml
[wait_push]
enabled = true
notify = "https://ntfy.sh/<topic>"   # default: the [guard] notify one
```

One push per wait, naming the session and whether it needs a permission or an answer, with a link when it runs with Remote Control; never the request itself, nor a title Claude Code made from the conversation, except one you asked for with a bare `/rename` (an unnamed session is its folder and the head of its id). A push that fails is not retried; `hook.log` in the data folder says so. Claude Code sends the event after about six seconds without an answer, so a prompt you answer at the keyboard pushes nothing. With the `beacon` extra, `beaconry list crowsnest-waits` shows them, and `beaconry silence crowsnest-waits <session> --for 4h --reason "at my desk" --by me` quiets one.

## The event log, and messaging from anywhere

Everything crowsnest learns lands in one append-only plain file, `~/.local/share/crowsnest/events.jsonl`: one JSON object per line, never rewritten, rotated to `events-<time>.jsonl` beside it past 4 MiB and never pruned. It is the source of truth the other views are built from. `crowsnest watch` streams it, the page is a view of it, and you can always open it in an editor. Every line has `event` and `at`, and usually `name`, `session_id`, `project` and a one-line `detail`:

| event                                                   | written by                                           | when                                                                                                               |
|---------------------------------------------------------|------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------|
| `stop`, `notification`, `ask`                           | `crowsnest hook`                                     | a turn ended; a session wants its person; a turn ended asking for something                                        |
| `intent`                                                | the courier                                          | a request from the page’s console, handed to the watching session                                                  |
| `started`, `exited`, `busy`, `idle`, `waiting`, `error` | the courier, with `[courier] record_registry = true` | the registry changed (`source: "registry"`, plus `home`, `status` and `status_at`, the registry’s own time for it) |
| `message`                                               | `crowsnest tell`, the courier                        | a message was posted to a session (`from` says who sent it)                                                        |

`at` is always when the line was written, so the file is in time order. A line carries no id field: the log is never rewritten, so its own bytes identify it, and `crowsnest log --json` gives each record that hash as `id`. With `[event_log] cloudevents = true` in the config file (off by default) each new line is a [CloudEvent](https://cloudevents.io) instead (`specversion`, `id`, `source`, `type`, `subject`, `time`, `datacontenttype`, `data`), so logs gathered from several machines deduplicate on `(source, id)`; `crowsnest log` and `crowsnest watch` read both forms, and give the envelope’s `source` as `origin`. Restart every running `crowsnest watch`, and any program that imports `crowsnest.watch`, before turning it on: one started by an older version does not know the new form. A reader ignores an event it does not know: new ones are added, never renamed. `crowsnest log` is the quick view, for you or for an agent about to message a session:

```bash
crowsnest log                            # the last hour, one line each
crowsnest log --since 3h --session parser-tests
crowsnest log --events message,ask --json
crowsnest log --path                     # where the file is
```

**Messaging from anywhere.** `crowsnest tell <session> --text "..."` (or the text on stdin) posts a message straight into a live session’s inbox socket, the one Claude Code’s own cross-session messaging uses, from any session, script or scheduler, at no model cost. It delivers to an idle session (a busy one with `--busy-ok`; never one waiting on its person), only after checking that the socket is held by the very process the registry names, so a reused pid never receives someone else’s message, and it writes a `message` line to the log. `--exact` takes only a whole name or id, never a prefix (for a script nobody watches); `--sender` says who it reads as from; `--expects-reply` says you wait on an answer, so the relations graph draws you as waiting on that session until it messages you back. A session on another machine has no socket here and is refused. Whether the session takes the message is its own `crossSessionInbound` setting: unless it is `accept`, the session may hold the message for its person or drop it unread, so `tell` warns (`held_likely` in `--json`), and `--require-accept` refuses such a session instead (exit 69 with `--json`), for a script that would rather take another path at once. Inside a session, Claude’s `SendMessage` tool does the same and keeps a reply address; `crowsnest tell` is for everything else, and for messages that should be on the record.

**Two switches in the courier’s table, both off by default**, so a machine whose config says nothing behaves as it always did:

```toml
# ~/.config/crowsnest/config.toml
[courier]
remote = "me@myserver:/srv/crowsnest/db"
record_registry = true   # each minute tick writes the registry's changes to the event log
deliver_intents = true   # the page's Ask/Tell go straight to the session they name,
hold_minutes = 60        # held while that session is busy or waiting, at most this long
deliver_sources = ["console"]   # whose intents skip the watching session (the default)
watcher = ["cn"]         # the watching session: posted to, not only logged for
```

With `deliver_intents`, an intent reaches its session without a watching session in between: the session named exactly (never a prefix), and only when its home’s `crossSessionInbound` is `accept`, since otherwise it would sit unapproved. An Ask with no text becomes a status request. The session reads the text marked as typed on the console page, with no more authority than a message from another session; that is also the trust it changes: page text reaches a session without the watching session reading it first. A `start`, an intent for a session that is gone or has no inbox here, and one held past `hold_minutes` still go to the watching session, as before.

**Busy with a background task is not busy (#561).** Claude Code’s registry says `shell` for a session whose turn has ended while a background task (a `run_in_background` command, a Monitor such as a lookout’s `crowsnest watch`) still runs. It sits at its prompt, so a message starts a turn as it does for an idle one, and the courier and `crowsnest tell` deliver to it at once. Everywhere you read the state (the roster, `show`, the watch’s lines, the tree, the page) it says **busy with a background task** (`bg task` in an eight-character column), never `shell`, which read as a pane that had dropped to its terminal; the JSON and the event log keep Claude Code’s word. Your own message (an `owner_sources` message that is proven, or one you approved on the page) also goes to a session that is busy, between two of its tool calls, as your own typing does: it waits only for a session that is waiting on you. If its hold still runs out, it is **not delivered**, said as such and pushed to you, never passed to the watching session as a request to weigh. A message no session took is `failed`, `undelivered`, never “handed”. Your own message (from a source in `owner_sources`, or typed on the page) held for five minutes gets one push (`approve_notify`, else `[guard] notify`), and so does one that is not delivered; several in one minute make one push, and the push carries its words only with `approve_reveal`. After delivery, the courier looks for the session taking it up (the message in its transcript as a prompt, or fed in between tool calls; its arrival in the inbox does not count) and the status then says when it started on it. While a message waits on the courier, `crowsnest intent status` also says when the courier last ran, once that is more than three minutes ago: its machine may be asleep or offline. The courier publishes which sources it holds for your tap (`approve_sources`, beside its limits in the store), and `intent put` on the store’s machine says “waiting for your approval” only for those.

**Who wrote it decides whether it skips the watcher.** Every intent says its `source`: the page stamps `console`, and a confined surface pins its own (`crowsnest intent put --source claude-ai`, which hatchway’s claude.ai connector passes, its caller unable to change it). Only the sources in `deliver_sources` (default: `console` alone) are delivered directly; any other, and an intent that names no source, goes to the watching session first, marked `(from <source>)`. A listed connector’s intent arrives signed by that connector, under a note saying its words may carry text other people wrote. `--max-per-hour N` is one source’s hourly limit (see below: past it, messages wait their turn). So with `deliver_intents` on, `crowsnest intent put` from a shell reaches its session directly only with `--source console`, and an intent queued before sources existed (or from a page tab opened before) goes to the watching session, tagged `(source unknown)`: nothing is lost while a watcher runs.

**Name the watching session, or nothing reaches it unless a watch is armed.** What goes to the watching session is always one `intent` line in the event log, which only a `crowsnest watch` that session runs reads: when no watch runs, the intent says “handed” and nobody has read it. `watcher` names the lookout (exact session names, first live one wins), and the courier then also posts each such intent to it through the switchboard, between its tool calls if it is busy, as a message saying whom it was for and why it came to the lookout, under the same sender and note as a direct delivery. While no named watcher can take it (gone, waiting on its person, a home that would hold it for approval) it is held, for at most `hold_minutes`, and then its status says it is only in the event log. Rename the lookout, and update `watcher` with it.

### A connector that speaks for you: one yes, and a canary

A connector the person speaks through (claude.ai’s MCP tools, whose client may or may not ask before each call) can be listed in `[courier] owner_sources`. Its messages then go straight to the session they name, as the person’s own words, under a note that says where they came from (not that each word was read) and that they authorise nothing the session’s own rules would not. The path, end to end:

1. The client calls the connector’s message tool. The connector marks that tool `destructiveHint: true`, so a client that honours it can ask first; **whether it asks is the client’s per-tool setting, which the server cannot see.** Set to always allow, no card appears and the call goes through.
2. The connector’s confined gate (hatchway) runs `crowsnest intent put tell SESSION --source <connector> --max-per-hour N`: the source is pinned, and so is its hourly limit N, which the courier enforces (step 3).
3. The courier, once a minute on the machine that runs the session, copies the store, releases at most N of the source’s messages in any hour (oldest first; the rest wait, `queued`, their place in the queue as their status line), delivers through the switchboard, and copies the session’s answer back. With `owner_screen = true` (the default) a message whose text matches the screen (destructive commands, secrets, encoded payloads, look-alike letters, an instruction to ignore instructions) is held for a tap on the console page instead; length alone never holds. `owner_screen = false` makes the client’s card the only yes.
4. The session answers with `crowsnest intent answer ID "…"`, and the connector’s status tool reads it. A watching session gets an intent as one line of `crowsnest watch`; when that line is cut, it ends with the command that prints the whole text, `crowsnest intent show ID`.

**What can break, and what says so.** The client’s card is off (nothing breaks, but nobody asked); the gate refuses (a rule, or a full queue: three hours’ worth already waiting); the courier is not running (the message stays `queued`); a screen or an `approve_sources` entry holds it (`waiting for your yes`); the session is gone, busy, or never answers. `crowsnest canary SESSION PROFILE --host HOST` sends one message carrying a fresh word through the same gate rule the connector uses, follows it, and prints `ok`, or `FAILED at STAGE` (send, held, failed, delivery, answer) after a push to the courier’s `approve_notify` (or `[guard] notify`). Run it daily against a session kept for the purpose. A message waiting behind the hourly limit, or refused by a full queue, is `skipped` (exit 75), never an alarm: the canary shares the connector’s source, so it checks the real path and also counts against its limit. The client’s own front door (its sign-in and its card) is outside the check, since a scheduled job cannot be a person in a chat.

**The trade.** With the card off and `owner_screen = false`, anything that can make the client call the tool (a page or document the model read, telling it to) can message a live session, up to the hourly limit. What still bounds it: the limit, the note under every message, and each session’s own permission rules and checks, which the message cannot raise. Keep the tool on “ask” unless that trade is the one you want.

**Proof that a message came by that path (#486).** The `source` field is something any local process can fill in: `crowsnest intent put --source claude-ai`, or a file written into the store. To make an owner source’s messages need proof, give the courier the source’s public key, and have the connector’s own process sign each message with the private key:

```bash
crowsnest intent mark-key --out ~/.config/<connector>/owner.key   # prints the public key
crowsnest intent mark tell SESSION --source claude-ai --key-file ~/.config/<connector>/owner.key < text   # prints a mark
crowsnest intent put tell SESSION --source claude-ai --mark MARK < text
```

with `owner_keys = {claude-ai = "<public key>"}` in `[courier]`. The courier then takes a `claude-ai` message as the owner’s only when its mark was made with that key for exactly this kind, session, text and source, at most a day before the courier first saw it, and never used before. Anything else goes to the watching session, saying why. The courier holds only the public key, so nothing on its machine can make a mark; whoever can read the private key can, so keep it with the connector’s process alone. A source with no key is taken on its field, as before. Checking needs the `marks` extra (‘crowsnest[marks]’).

**A mark is for one courier (#510).** Without more, a mark proves who made it but not which courier it is for, so one made for this courier could be copied into another courier’s store that holds the same public key. Give each courier a name, `mark_destination = "mac"` in `[courier]`, and have the writer make its marks for that name (`crowsnest intent mark ... --dest mac`; the page server’s approvals with `$CROWSNEST_MARK_DEST`). The name is signed but not written into the mark, so the mark’s shape does not change. A courier with a name takes only marks made for it; one without takes marks made for none, as before, and refuses one made for a name. So switch the writers and the courier together, best while nothing waits in the queue: a message signed the old way, queued, waiting for a busy session or approved on a held card, is checked again at every tick, and after the switch it goes to the watching session (the safe side: nothing is lost, and nothing is delivered as the owner’s). Turn it on only once every writer of a keyed source can sign for the name. It protects only between couriers that each have a name of their own: give every courier that holds the same key a different one, and the page server’s `$CROWSNEST_MARK_DEST` the name of the courier that reads its store. A name with no `owner_keys` or `page_key` does nothing.

**What a mark does not prove.** It proves the writer’s process made the message: for `claude-ai`, that the connector’s tool was called. It does not prove the owner agreed to it: text a session plants where the assistant reads it can lead it to call the tool. Only a hold for the owner’s tap closes that (`approve_sources`).

**A direct `tell` can carry the mark too (#572).** `crowsnest tell SESSION --text T --source S --mark M` takes a mark that source `S`’s own writer made, with its private key, over `{"kind": "direct", "session": SESSION (the session's whole id), "home": HOME or "", "text": T stripped, "source": S}` (`crowsnest.switchboard.mark_direct` makes one, for `[courier] mark_destination` when set). A mark that does not hold delivers nothing and exits 77. One that holds is kept, and the message tells the receiving session to run `crowsnest mark-check REF` itself. The check that counts is that one: any process on the machine can write a note, but only the key makes `mark-check` print VERIFIED. It runs in the receiver’s own process, with its own `owner_keys`, checks that the mark was signed for that very session (its own id, from its own environment: a name or a registry record is something any local process can write, so `SESSION` must be the session’s whole id), spends the mark once, and prints the text the owner signed, which is the text to act on. It refuses to run with `CROWSNEST_CONFIG` or `CROWSNEST_DATA_DIR` set, and names the config and key it used. A mark is sent once, and kept only once delivered. The sender and the receiving session must share one data directory. Anyone on the machine who can read that directory can spend a mark before its receiver does; the receiver then reads “already checked”, which fails safe. The kind `direct` keeps a mark made for a `tell` from passing as an intent’s, and the reverse.

**What the mark defends against, and what it does not.** The owner mark defends against other machines and pasted text, not against processes running as the owner. A process running as the same user on the courier’s machine can already edit `~/.claude`, the shell profile and every config file, so it can also delete the courier’s state (replaying a mark inside its day, #497) or rewrite `owner_keys` (#498). Moving the keys and the courier state where sessions cannot write (a separate user, or the keychain) would stop an agent that drifts by accident, not a determined local process, and is out of scope. That includes the case the paragraph above names: a session misled by planted text runs as the same user, so it too could rewrite `owner_keys` or replay a mark, and the mark does not stop it. What stops it is the hold for your tap (`approve_sources`): a message held there goes only when you approve its card. So keep sources a session could be led to use under that hold (#547).

### Sessions on another machine (#284)

The courier runs on one machine, and by default it delivers only to sessions on that machine: a message for a session on another one goes to the watching session. To reach another machine’s sessions, name its home (a `[[homes]]` entry with `remote = true`, the synced copy the roster reads) and the ssh destination of that machine:

```toml
[courier]
deliver_hosts = {server = "my-ssh-alias"}       # empty by default: nothing crosses machines
deliver_command = "/path/to/bin/crowsnest"       # the far side's, if ssh's PATH lacks it
```

The courier must read every home to find a session in one: run it as `crowsnest courier --all-homes`. Without it, it reads only its own home, never finds a session on the other machine, and hands the message to the watching session as having no live session of that name.

A message for a session in that home then goes over `ssh -T -o BatchMode=yes` (no agent, X11 or port forwarding), with the text on stdin, to `crowsnest post SESSION_ID` on that machine. The far side checks everything again against its own records, as a local delivery does: the session is live there (never one it only sees through a synced copy, so there is no second hop), its home sets `crossSessionInbound = "accept"`, and it is idle (the watching session also takes one while busy, between two tool calls, as it does on the courier’s own machine). It posts only a message in crowsnest’s own wrapper, exactly as sent and exactly in its shape: crowsnest writes the sender line (the sender’s name in quotes) and the courier’s note itself, and every line of the message starts with `> `, so no text, however it is spelled or worded, can pass for a second sender line, a note or the end of the wrapper. A sender’s name keeps only letters, digits, spaces and `-_.@/`. Upgrade crowsnest on both machines together: each refuses a message in the other’s wrapper until they match. Any local process could run `crowsnest post`, so the wrapper may carry no note that speaks for you or the page: the courier sends such a message to another machine with a note saying it was carried from elsewhere and cannot be checked there, to be weighed as a request. A text it already posted to that session within a day is not posted again, so a retry after a lost answer delivers nothing twice. After a hop that failed or lost its answer, the courier hops again on each tick while the message is held, even when the synced copy shows the session busy (the post may have gone through): the far side answers a repeat as done. A hop that timed out is held for up to twice `hold_minutes` before the message goes to the watching session, so that retry has its chance. Its event line names the sender the wrapper claims (`from`) and the session that really ran `crowsnest post` (`by`, nobody for the courier’s ssh hop), with `via_ssh` when it came over ssh. Any refusal or failure of the hop holds the message, as a busy session does, and the far side’s words stay in the courier’s local log, never in the store the page reads. An unreachable machine is tried once a tick. The hourly limit, the burst, the screen and the approval card all stay with the one courier. Only the courier’s own config file names a host; no message or document can.

### The hourly limit: messages wait their turn, and only you raise it (#288)

A connector’s messages carry its hourly limit (`--max-per-hour N`, pinned by its gate). Past it, nothing fails: the courier releases at most N of that source’s messages in any hour, oldest first, and a later message never overtakes an earlier one. `intent put` says on a second line that the message is queued behind the limit, and `intent status ID` gives its place (`waiting for the hourly limit (10 an hour from claude-ai): 2 ahead of it; room from about 18:05 UTC`). A message still waiting can be withdrawn. `intent put` refuses only when three hours’ worth already wait, so a flood stays bounded, and a waiting message is screened when its turn comes, like any other.

```bash
crowsnest intent limit claude-ai 0     # pause: its messages keep waiting, none is released
crowsnest intent limit claude-ai 5     # lower: applies at the next tick
crowsnest intent limit claude-ai 15    # raise: held for your Approve on the page, applied only then
```

The page’s own messages (`console`) are never limited. Until you set one, a source’s limit is the smallest its waiting messages carry, never above 10. The limit you set is kept in the courier’s own state, never in a store document, so nothing a connector writes can change it, and it stays until you change it again (it then wins over the connector’s pinned N). A raise is shown on the page’s approval card like a held message; only the page’s own Approve applies it, and an approve document from any other source is refused. One raise per source waits at a time (whoever asked can withdraw it), a later change supersedes it, and the limit applied is always the one the card’s words say. Each change goes to the event log and is pushed. Anyone may ask (a session, the CLI, a connector given a rule for it); lowering is always safe, so it needs no tap. The design and its security argument: `docs/adr/0001-hourly-limit-queues.md`.

**A burst limit (#290)** spreads a rapid series out: with `burst_per_minute = 3` in the `[courier]` table, at most 3 of a limited source’s messages are released in any minute, and the rest wait in the same queue, oldest first (`waiting for the hourly limit (10 an hour and 3 a minute from claude-ai): next in line; room from about 18:06 UTC`). It holds nothing for a tap, so it protects a voice setup (`owner_screen = false`) too, and with it on, the hourly limit can be raised to a high ceiling with `intent limit`. It is off (`0`) by default, never applies to the page’s own messages, and is set only in the config file, never by a document. `burst_per_minute` also takes a table, `burst_per_minute = { claude-ai = 3, "*" = 1 }`: each source’s own entry, else the `*` one, else no burst limit. The courier publishes the table beside the hourly limits, so a sender’s budget line says that its messages “go out at most N a minute”, rather than reading as if all of them would arrive at once (#435). **A per-session rule (#435)** bounds what one conversation can do to one session, or to many: `per_session = 3` (with `per_session_minutes = 10`, at most 60) lets at most 3 of a limited source’s messages reach one session in 10 minutes, and `new_sessions_per_minute = 1` lets it reach at most one session a minute that it has not messaged in 30 days, so a message sent to every session goes out one new session a minute. A message held back waits in the same queue with its own line (`waiting for the hourly limit and the per-session limit (3 to one session in 10 minutes from claude-ai): room from about 18:10 UTC`), takes no room, and does not hold up the messages behind it for other sessions. Both are off (`0`) by default and never apply to the page’s own messages. They are rules behind the courier’s `limiter=` seam, which runs them before the hourly limit and the burst, so a rule can hold more back but never let more through. A release whose message then sends nothing (the screen refused it, its delivery failed) gives its room back; one held for a busy session keeps its place in the hour, spends burst room only when it goes, and counts for the per-session rule only when it reaches its session: the rule is asked again before it goes, so a session busy for a while gets its backlog at the rule’s pace, oldest first, never all at once. Time a rule keeps it back counts against `hold_minutes`: once that is over, the watching session takes it, as it takes a message whose session stayed busy, so nothing arrives stale. While it waits, its line says which limit holds it (`held for fixer by the per-session limit ...`). With `new_sessions_tap = true` as well (#445, off by default), the first message to such a new session is held for your tap on the page instead of going: it gets the same card, push and expiry as any message held for approval. At most `new_sessions_per_minute` of these taps are asked a minute, so a fan-out cannot flood you with cards. A further message to that session waits for the tap and never makes a second card, and once you approve, the session is known and the next message to it goes. A decline or an expiry makes the next message ask again. It applies only to `ask` and `tell` sent to a live session (a misaddressed message costs no card, and a `start` is never held), and only to `owner_sources` with `owner_screen` on. With it on, every message from such a source meets the rules, pinned to a rate or not. Anywhere else no tap can be made, and the message waits as before.

`crowsnest intent queued` (`--source`, `--json`) lists the messages waiting behind any of these limits, oldest first with their place in the line, so a sender that lost an id can find it and `crowsnest intent withdraw` it; `intent held` lists only what waits for a tap.

**A model screen (#434)** can look at an owner source’s text after the deterministic screen let it through: `model_screen = true` in the `[courier]` table (off by default; ignored with `owner_screen = false`, since a hold must be tappable). A fresh, stateless `claude -p` (no tools, no MCP, no session kept, a fixed system prompt, an empty folder, hooks quiet) reads the normalised text fenced as data and answers one label, `ok` or `hold`. Only `ok` lets the message through; another answer, a timeout, a failure or a spent time budget holds it for the page’s Approve. It can only tighten: it is not asked when the deterministic screen already holds, a guess never refuses, and the label is kept in `data_dir()/courier/model_screen.jsonl` beside a hash of the text, never in the document or the answer the sender reads.

### Held actions: another tool’s hold, approved on the page

Another tool on the machine sometimes holds something for you, for example a post it will not publish until you say yes. Held actions run on Linux and macOS only: on Windows `[courier.actions]` is a config error and `intent hold` refuses. Name the command it runs once you approve, by absolute path, in your config file:

```toml
[courier]
page_key = "<the page server's public key>"   # required: see below
action_timeout = 60                           # seconds a command may run (at most 120)

[courier.actions]
post = ["/usr/local/bin/sometool", "release"]  # a name = the command and its arguments; empty by default
```

At each tick the courier notes which actions it carries for the store (a small file, not secret, beside the keys). The tool then holds an action with `crowsnest intent hold post KEY`, the text you should read on stdin; it is refused (exit 2, one line, nothing held) unless a courier on this machine carried the store with that action in the last 3 minutes and can run its command (the refusal says when it was last seen); a courier whose config has no actions withdraws that note. It prints the approval’s link, then its id (`--json` for `{"id", "link", "reused", "status"}`). Exit codes: 0, a card waits for this key with this text (new, or the one already held); 3, that action is already settled, whatever the text (`already done: ...` or `already failed: ...`); 4, a card waits for this key with another text, and nothing was changed; 2, refused, no card. The courier holds it for your tap at its next tick, with a push titled “Something is waiting for your approval” that never carries the text, and the card shows it under Approvals as “Held action: post”. It goes through no screen and no limit, and counts against no source’s hourly limit. Approve runs `/usr/local/bin/sometool release KEY` with the approved text on stdin, after that tick’s messages; until it has finished the action’s answer reads `approved: runs within a minute` (or `approved: running`). Decline, expiry and a withdrawal from the page run nothing, and `crowsnest intent status ID` says what became of it.

**A store’s held actions may be carried by another machine’s courier.** The store your Approvals reads may live on one machine (B, where its files are a local path) while another machine’s courier (A) carries its messages over ssh. A tool on B can still hold actions in it: set `actions_store` in B’s `[courier]` table to that local path (B needs `page_key` too):

```toml
[courier]
remote = "..."                         # what B's courier carries as before (its messages)
actions_store = "/srv/console-db"      # a local store whose held actions B's courier carries
```

Every courier has an id for each store it carries (random, not secret, beside the keys), and `intent hold` writes it in the action; with `actions_store` set, `intent hold` holds in that store unless `--store` says otherwise. Each `crowsnest courier` run on B then does, after its usual tick, an actions-only pass over `actions_store`: it takes up the actions that name it and the Approve, Decline and Withdraw taps on them, and touches nothing else there (no message, no limit, no live status). A’s courier leaves every action naming another courier, and every tap on one, exactly as it found them; and a courier pushes back only the documents it wrote, never a copy it only read, so the two never overwrite each other. With `actions_store` set, `remote` carries no actions: an action found there is failed as not configured, and a card held there for this courier before you set `actions_store` is failed with its taps, saying to hold it again. It is an absolute local path, not the store `remote` names (a `host:path`, a URL or a relative path is a config error) and, as `[courier.actions]`, refused on Windows. `intent hold` never answers 0 for a card held for another courier: it exits 4 and says so.

One exception to leaving another courier’s actions alone: a card held for a courier that never settles it (that machine is gone, or lost its id) would wait forever, so a courier carrying the same store in a normal tick (never an actions-only pass) expires it, with its taps, once it is past the deadline its owner wrote on it (for a card never held, a week after it was held) and a margin as long as this courier’s own approval window, at least an hour. It touches only a card still waiting for a tap, runs nothing and needs no key, and an owner still running has expired its own card well before. A card that is failed this way, or as moved, also stops waiting in Approvals. An action whose courier field is not a courier id belongs to nobody, and the next normal tick fails it. Mirrors are per store (the courier’s old shared mirror moves to its store’s at the first tick that finds it free, leaving a link behind for a courier of the old version still running), and a session’s answer and the Approvals listing look only in the mirrors of the stores your config names.

**The key is a secret**: whoever holds it can make the tool act. It never enters the store, so it is never mirrored, pushed or shown: `intent hold` keeps it under your home folder, in `~/.local/share/crowsnest/action-keys/<a hash of the store's path>/` (folders 0700, one 0600 file per action), whatever data directory the environment names, so `hold` and the courier always agree. The courier reads it when the command runs and removes it once the action is settled; each tick also removes a key file older than five minutes whose action is settled, any key file older than the approval window plus an hour, and leftover temporary files; a missing or unreadable document alone never removes a key. This is why `intent hold` needs the store, and the courier, on this machine. The key is also an argument of `intent hold` and of the command, so other processes of the same user can see it while those run: held actions protect against callers confined to a tool surface (a connector), not against local processes of your own user.

The command’s contract: the key is its last argument and the approved text its stdin. That text is what you saw on the card (normalised: control and invisible characters removed), so a tool must not compare it byte for byte with its own copy. Exit status 0 means done, and the first line it prints is shown on the page (so print a short status line, never the key or data). Exit status 75 means busy or temporary, outcome unknown: a tool that finds its own per-key lock held either waits or exits 75. Any other exit settles the card failed with the exit status and the last line of its error output, and that is final. It runs with no shell, as the courier’s user and with its environment, in a process group of its own that is killed after `action_timeout`. A run whose outcome cannot be known (a timeout, exit 75, a command that could not start, a courier that stopped mid-run) is started again on a later tick, no sooner than `action_timeout` after the previous start, at most 3 times, then settled failed with “it may have run: check before sending it again”. A run another tick started is recorded with its process’s id and start time, and never signalled: while that very process lives (a reused process id has another start time and is not taken for it; when the start time cannot be read, any process with that id counts), no second run starts, for up to an hour, after which the card is settled failed the same way. So the command must be idempotent for a key, and safe under two calls at once with one key: its own per-key lock is what covers an earlier call that is still running.

What a command printed is shown only after its control, format and direction characters are removed, sanitised and clipped like every answer, and dropped whole when, compared on letters and digits only and in any case, it holds 8 or more consecutive characters of the key’s secret part, what follows its last `:` (so a key printed in spaced or dashed groups is caught, and an id or date shared with the key’s first part is not).

What can and cannot: a document names an action only by one of these names, never a command, so only your config file decides what runs. Actions need `page_key`: without the page’s mark an approve would be taken on its `source` field, which any local process can write. `crowsnest intent put`, which a confined connector calls, can never write an action or an approve, nor use the source `action`, and only the page can withdraw an action. Nothing runs without an approve that passes every proof a held message’s does (the page’s mark, the same text, before it expires). An action whose name the courier’s own config does not have, or whose key is not on its machine, is settled failed and never shown. Losing the courier’s state would allow an approve to be replayed within its mark’s day, as for a message; the command’s idempotence is what bounds that.

## One walk, end to end

A morning with a fleet, from the lookout session. Everything in italics is something you say; everything else it does.

1. **Open it.** `claude -n lookout` in the directory you ran `crowsnest init` in. Its `CLAUDE.md` and the `SessionStart` hook put the roster in front of it before you type anything.
2. *what needs me?* — it sends the `crowsnest-scout` subagent, which reads the ledgers, then the roster, and hands back a page: who is waiting, who just finished, what is working. The rosters never enter the lookout’s own context.
3. *start something on the parser tests* — the `crowsnest-dispatch` skill: it names the session, writes a brief that is pointers rather than prose (the issue URL, the acceptance line, the reply contract), and runs `crowsnest spawn parser-tests --cwd ~/proj/parser --prompt "…"`. A new terminal session appears, named, in that directory. It subscribes once with `notify_when_idle` and stops looking.
4. **It is told when that finishes** — from the one idle notice, or, when it ends on an error or (with the hooks wired up) on a question, from the `crowsnest watch --once --kinds loud` it runs in the background. Either way you hear about it without asking.
5. *what did it do?* — `crowsnest ledger parser-tests`. The worker wrote that file itself, under the `crowsnest-worker` skill, which every session on the machine has; the lookout only reads it. `crowsnest brief parser-tests` adds openloops’ dated digest of the same session, still without opening a transcript.
6. *give me a page* — the `crowsnest-report` skill: `crowsnest report --fragment --out fleet.html`, published with the `Artifact` tool, one link, stable across re-publishes.
7. **From your phone**, later: you highlight the row for `parser-tests`, comment *ask it what is left*, and send it to Claude. The lookout wakes on the comment, answers from the ledger, replies in the thread, resolves it, and re-publishes the page.

At no point does the lookout edit a file in any of those repositories, or read a transcript itself. That is the whole design: the corpus sessions hold the context, and the lookout stays small enough to `/clear` at any moment.

## What it ships for agents

|                            | What it is for                                                                     |
|----------------------------|------------------------------------------------------------------------------------|
| `crowsnest` skill          | be the lookout: the three tiers, and the rules that keep it small                  |
| `crowsnest-dispatch` skill | hand a corpus of work to a session instead of doing it                             |
| `crowsnest-report` skill   | the page, publishing it, and acting on comments left on it                         |
| `crowsnest-worker` skill   | for every *other* session: answer a status request in five lines, keep your ledger |
| `crowsnest-scout` subagent | do the reading in a fresh context and return a page                                |

`crowsnest install-skills` links all of them into `~/.claude` (or `--target`) and never overwrites anything that is not already ours. The worker skill installs everywhere by default, because any session on the machine may be asked.

## What the hooks add

`crowsnest init --hooks` registers two user-wide hooks that watch, both asynchronous so they never delay a turn: `Stop` (a turn ended; the session’s last words go to its ledger and the event log) and `Notification` (a session asked for something). It puts the roster-on-start hook only in the crowsnest directory’s own `.claude/settings.json`, so no other session is handed a roster. An `idle_prompt` notification (a session merely sitting idle) is recorded but never streamed as `needs-you`.

**A hook you turn on yourself: `plain-command`.** Claude Code holds a command it cannot follow and asks a person, and a session working alone then waits until somebody looks. `crowsnest hook plain-command` reads each Bash command before it runs, refuses such a command at once and tells the session to put the steps in a script and run `bash that-script.sh`; you are asked nothing. It refuses an expansion only zsh knows, `sed -i` with escapes among other commands, `rm` on a variable that may be empty, and a heredoc with more commands after it where the command also removes a file or edits one in place. `crowsnest init --hooks` leaves it out until the config file asks for it:

```toml
[plain_commands]
sessions = "spawned"      # act in the sessions crowsnest started; "all" for yours too; "none" is the default
allow = ["any-heredoc"]   # rules to leave out; this one (every heredoc with more after it) is by default
```

`"spawned"` goes by the ids crowsnest recorded: a session it started or resumed, not one whose id changed since (`/clear`).

## What it reads

- `~/.claude/sessions/<pid>.json`: written while a session runs. Name, session id, working directory, `busy` / `idle` / `waiting`, and when waiting, what for. Checked against a live process before it is reported, because a crash leaves the file behind.
- `~/.claude/projects/<slug>/<session-id>.jsonl`: the transcript. Read from the end, widening until one human prompt is in view; `turns` reads the whole file on request.

What a transcript’s content *means* is [openloops](https://github.com/thorwhalen/openloops)’ business, and crowsnest calls it rather than re-implementing it. openloops deliberately never looks at whether a process is running; crowsnest is that other half.

## What it writes

Nothing into a repository, and nothing into another session except the messages below. Everything crowsnest writes is its own and lives under `~/.local/share/crowsnest` (`$CROWSNEST_DATA_DIR` or `$XDG_DATA_HOME` if you set either):

- `ledger/<name>.md`: one per session, as above.
- `events.jsonl`: the event log, one line per event, append-only, rotated by size (see [The event log]()). `crowsnest watch` tails it; `crowsnest log` reads it.
- `eventlog-registry.json`: the registry as the courier’s last tick saw it (status, name and times only; private to you), when `[courier] record_registry` is on.
- `hook.log`: one line for anything `crowsnest hook` swallowed, so “the hook did nothing” is a question with an answer.
- `attention/<item-id>.json`: one per item you have marked seen, put off, handled or noted. Shared by every account on this machine, because the data directory is per user.
- `guard/`: the guard’s last tick (`last.json`), every close it made (`reaped.jsonl`, with the line that resumes each), and a cache of which folders each transcript names.

The only other writes in the package are `crowsnest tell` (and the courier with `[courier] deliver_intents`), which posts a message to a session’s inbox socket, `crowsnest spawn`, which starts a session, `install-skills`, which writes symlinks, and the guard: `oom_score_adj` on Linux, and the SIGTERM of `crowsnest reap --apply`.

## From Python

```python
from crowsnest import (
    roster,
    show,
    turns,
    brief,
    events,
    live_sessions,
    spawn,
    read_ledger,
    update_ledger,
)

roster()["counts"]  # {'waiting': 1, 'busy': 1, 'idle': 30, 'other': 0}
show("monitor")["activity"]["last_assistant_text"]
brief("monitor")["digest"]  # openloops' dated digest, or None if there is none yet
update_ledger("monitor", state="working", open_questions=["squash or rebase?"])
read_ledger("monitor")["fields"]["last_said"]
for event in events(interval=5):  # forever
    ...
spawn("demo", cwd="/path/to/repo", prompt="run the tests")["pid"]
```

Every function takes `home=` (the Claude Code config directory; a synced copy of another machine’s works the same way), the readers take `is_alive=` (how a registry pid is confirmed running), and everything that writes takes `ledger_dir=` or `events_path=`.

## Not in crowsnest

Killing or resuming a session is [xa](https://github.com/thorwhalen/xa)’s job (`xa spawn` is also the pointed replacement for `crowsnest spawn`’s spawner seam, adding hosts and a phone web UI). Asking a session a question is Claude Code’s own `SendMessage`; the skill says when.
