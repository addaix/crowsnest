# ADR 0002: a session says on GitHub which issue it is working on

Status: accepted, 2026-12-04. Code: `crowsnest/ghclaims.py`; commands `crowsnest claim`, `release`, `claims`.

## Context

The owner runs Claude Code sessions on two accounts and several machines. Sessions pick work up from GitHub on their own (a dispatch names an issue, a burn takes the next ready one, a sweep fixes a PR). Until now two sessions avoided each other through a roster census and messages between lookouts, which miss anything a session takes from GitHub by itself, and which cannot see across accounts or machines unless someone asks.

GitHub's native issue status (`In progress`) already says *that* someone has an issue, and the `ge` and `github-memory` skills already set it (ge's ADR 0001, `addaix/ge` `docs/decisions/0001-native-issue-statuses.md`, which chose the status over progress labels and assignees). This ADR extends that decision; it does not replace it. It does not say *who*: every session writes through the same GitHub login, so neither the status nor an assignee can tell one session from another, and a status set by a session that died stays set.

## Decision

1. **A claim is the native status plus one comment, never a label.** The status stays the lock bit every tool already reads (`ge status`, `ge in-status`, GitHub's own boards). The comment says who holds it. A label would say nothing about who, would duplicate the status (`github-memory` keeps progress out of labels), and would need an expiry of its own. An assignee cannot tell sessions apart (one login). A new claim is a new comment; renewing a live claim edits it, and releasing rewrites it as *released*. Never re-using an old comment for a new claim keeps comment ids in the order claims were made, which the race rule below depends on.
2. **What the comment says depends on the repository's visibility**, read from GitHub at claim time; anything unreadable counts as public.
   - *Private*: the session's name, its account (`[[homes]] account`, else the home's name) and its claude.ai link, plus its session id.
   - *Public*: the session id only, a UUID that means nothing outside the owner's machines. No name, account, path, machine or link: the Remote Control id is not posted either, since it *is* the link. `crowsnest claims --recover <id>` turns the id back into the link, on a machine whose homes hold that session's transcript.
   - Both end with the same machine line, `<!-- crowsnest-claim {"v": 1, "session", "state", "at", "until"} -->`, which is what every reader parses. **Only a comment written by the authenticated GitHub login, whose last line is the marker, is a claim**: on a public repository anyone can write the marker (to block an issue forever, or to "release" someone's claim by its id), and a thread that discusses the format quotes it.
   - Visibility is the repository's `visibility`, read at claim time: `internal` (visible across an enterprise) counts as public. Where a claim may be posted is judged on the repository's canonical name, so a repository transferred to a client cannot be reached through its old name. Names and accounts are reduced to plain characters and the link must be a claude.ai session address, so a session name cannot inject markdown or HTML into a comment.
3. **Looking before taking is the claim itself.** `crowsnest claim <issue>` reads the issue first and refuses (exit 3, naming the holder and its comment) when another session holds a live claim, or when the status reads `In progress`/`In review`, no claim, live or stale, explains it (a person, or a session without crowsnest) and the issue changed within the claim's `hours`; an unexplained status on an issue quiet for longer is stale, like a claim past its `until`, so it never needs the owner. It reads this machine's own record first, so two sessions here are kept apart even on a repository where nothing is posted. The refusal says what an agent can do (take another issue, note this one in its ledger): the holder may be on another machine or account, where no message reaches it. `--take-over` claims anyway, only on the holder's or the owner's word. After posting it reads again: of two sessions that read "free" at once, the earlier comment wins and the later one rewrites its own as released and refuses. `crowsnest claims <issue>` reads without claiming.
4. **A claim ends in four ways, and nothing has to remember all of them.**
   - *Finish*: the PR's `Closes #N` closes the issue, and a closed issue is held by nobody, whatever its comments say. `crowsnest archivable` (a session saying it is done) releases everything it still holds.
   - *Stop without finishing*: `crowsnest release [<issue>]` rewrites the comment as released and puts the status back to `Todo`, only when this claim set it and it still reads `In progress` (a linked PR's `In review`, or a person's status, is left alone).
   - *The session ended* (closed, reaped, crashed): `crowsnest claims --tick`, which a timer runs every 15 minutes on each machine, releases the claims of sessions no longer in this machine's registry. No GitHub write happens inside a close.
   - *The session lives on*: the same tick renews a live session's claim once its `until` is within half of `[gh_claims] hours` (24 by default), so a session blocked on the owner, which takes no turns, keeps its claim without remembering anything. Claiming again renews it too.
   - *The machine went down*: nothing runs, and the claim lapses at `until`; past it the claim is stale and blocks nobody.
   - *Taken over* (`--take-over`, on the owner's word): the tick finds the claim held by another, marks its own comment released and leaves the status, which is the new holder's.
5. **Where a claim is posted is the owner's list, and the default is nowhere.** `[gh_claims] repos` lists `owner/name` patterns a claim may be posted on, and `never` lists those it may not, whatever `repos` says. Outside them (and with no table at all) a claim is kept on this machine only: the roster still shows it, GitHub is not touched, and the command says so. Team repositories (a client's issues, an organisation with outside collaborators) go in `never` or stay out of `repos`: posting there is the owner's yes, given by editing the list, never by a flag a session could pass.
6. **Readers.** A dispatcher reads before spawning (`crowsnest claims <issue>`), and leaves the claim itself to the worker, whose session the claim must name. The roster marks a session `[on owner/name#N]` from this machine's record (`data_dir()/gh_claims/`, one file per session id, shared by every account on the machine); nothing is fetched, as with every roster field. `crowsnest claims` lists this machine's record, live first; `crowsnest claims <issue>` asks GitHub, which is the medium shared by every machine and account; `ge in-status "In progress" --owner <owner>` lists every issue taken across an owner.

## Security argument

| Question | Answer |
|---|---|
| Can a stranger block an issue, or release my claim? | No. Only comments by the authenticated login are read as claims, and only when the marker is the comment's last line (tested). |
| Can a public comment name the owner, an account, a machine or a link? | No. On a public (or internal, or unreadable) repository the text is fixed apart from the session id and two times (tested). Names are reduced to plain characters, `@` included, and the only link a private comment can carry is a claude.ai session address. |
| What if a private repository becomes public later? | Its claim comments keep the name, account and link, and GitHub keeps every earlier revision of an edited comment in its edit history. Before making a repository public, delete its claim comments (`crowsnest claims <issue>` lists them). |
| Can a team's repository get a claim by mistake? | Only if the owner's `repos` names it and `never` does not, judged on the canonical name. With no table, nothing is posted anywhere. |
| What does a GitHub failure do? | `claim` on a repository it may post on fails with a message (exit 1); one it may not post on keeps the claim locally and says GitHub was not checked. `release_all` (from `archivable`) and the tick never raise: each failure is reported in its entry, within a deadline. |

## Alternatives considered

- **A label (`claimed`, `wip`).** Rejected: it says nothing about who, duplicates the status, and progress labels are what `github-memory` removed in favour of the status.
- **The assignee.** Rejected: one GitHub login for every session.
- **A shared file or the courier's store as the registry of claims.** Rejected: the problem is sessions that read GitHub and nothing else; the claim has to be where they look. The local record exists only so the roster can show claims without a network call.
- **The Remote Control id on public repositories**, so the link is one paste away. Rejected: the id is the link; posting it is posting the link. The session id needs one local command to resolve, which is the owner's own boundary.
- **Renewal from the Stop hook.** Rejected: a session blocked on the owner takes no turns, so its hook never fires, and every turn of every session would pay a check. The machine's timer sees every session, live or gone, at one write per claim per half-period.

## Not yet

- A pull request has no native status: a claim on a PR is the comment alone.
- openloops does not yet read claims; `ol` shows an issue's status, not its holder. Its planned "in flight" reader (thorwhalen/openloops#95) is where they belong. crowsnest depends on openloops, not the reverse, so the reader (`parse_body`, `claims_in`, `holders`, which import nothing from crowsnest) should move to openloops when #95 is built, and crowsnest import it from there. That reader needs one comment read per issue, so it should start from `status:"In progress"` search results, not every open issue.
- A team's shared task list with self-claiming (crowsnest#275) is the in-process counterpart; a claim here is for work that lives on GitHub.

## Consequences

- The owner's config gains `[gh_claims] repos` and `never`, and optionally `account` on each `[[homes]]` entry. Each machine runs `crowsnest claims --tick` every 15 minutes (a `whenthen` job on the Mac; the servers' timers likewise), with its own config table.
- The token burn's worker rules claim each item with `crowsnest claim`, instead of reading the last comments for prose claims.
- Skills that take issues (`ge`, `github-memory`, `crowsnest-worker`, `crowsnest-dispatch`, `landing-a-branch`) say `crowsnest claim` where they said `ge set-status ... in-progress`: one command sets the status and says who.
