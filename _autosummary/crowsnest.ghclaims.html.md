# crowsnest.ghclaims

A session says on GitHub which issue or PR it is working on (ADR 0002).

Sessions on two accounts and several machines pick work up from GitHub on their own, and
nothing told one that another already had it. A **claim** is two writes on the issue:

* its native status, set to `In progress` (issues only; GitHub’s own “someone has
  it” bit, which `ge` and `github-memory` already treat as the lock), and
* one comment per session, saying *who*: on a private repository the session’s name,
  account and claude.ai link; on a public one only the opaque session id, which
  [`recover()`](#crowsnest.ghclaims.recover) turns back into the link on a machine that has its transcript.

Every claim comment ends with a machine line, the same on both kinds of repository:

```default
<!-- crowsnest-claim {"v": 1, "session": "<id>", "state": "claimed", "at": ..., "until": ...} -->
```

Only a comment by the authenticated GitHub login, whose *last* line is the marker, is a
claim: anyone can write the marker into a public issue, and a thread that discusses the
format quotes it.

A session holds its claim until it releases it (`crowsnest release`: the comment says
*released*, and a status it set goes back to `Todo` when nobody else holds the issue),
the issue closes, or `until` passes (a stale claim blocks nobody). [`tick()`](#crowsnest.ghclaims.tick), run
by a timer, renews the claims of this machine’s live sessions and releases those of
sessions that ended. Before posting, [`claim()`](#crowsnest.ghclaims.claim) reads the issue and refuses when
another session holds a live claim, or the status says someone has it and no claim
explains who: that check *is* the “look before you take it”. After posting it reads
again, and the earlier of two racing claims wins: a new claim is always a new comment,
so comment ids follow the order claims were made.

A claim comment may also link to a **resolver** (`[gh_claims] resolver`, a URL with
`{session}`): a page behind the owner’s own login that turns the id into the session’s
name, account, machine, state, claude.ai link and what it is working on. The comment
itself still carries nothing but the id on a public repository; the page is built from
the **cards** ([`session_cards()`](#crowsnest.ghclaims.session_cards)) each machine’s publisher pushes beside its page.

Claims are posted only where the person’s `[gh_claims] repos` patterns allow the
repository’s *canonical* name (a transferred repository answers to its new one), and
never where `never` matches (team repositories). Elsewhere the claim is kept locally
only, so this machine’s sessions still keep off it and its roster shows it.

[`parse_body()`](#crowsnest.ghclaims.parse_body), [`claims_in()`](#crowsnest.ghclaims.claims_in) and [`holders()`](#crowsnest.ghclaims.holders) import nothing from crowsnest,
so a reader elsewhere (openloops) can take them as they are. Nothing here reads a
transcript’s content.

```pycon
>>> body = render({'session': 's-1', 'state': 'claimed', 'at': '2026-12-04T20:00:00Z',
...                 'until': '2026-12-05T20:00:00Z'}, private=False)
>>> 'claude.ai' in body, 's-1' in body
(False, True)
>>> parse_body(body)['session']
's-1'
```

### Functions

| [`claim`](#crowsnest.ghclaims.claim)(target, me, \*[, repos, never, hours, ...])   | Claim `target` for the session `me` (`session_id`, `name`, `account`, `link`).                                                                                                                                                                                        |
|------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`claims_in`](#crowsnest.ghclaims.claims_in)(comments, \*[, author])                   | Each session's latest claim among `comments` (GitHub's issue-comment dicts), oldest comment first.                                                                                                                                                                    |
| [`claims_on`](#crowsnest.ghclaims.claims_on)(target, \*[, gh, author, ...])            | What GitHub says about `target`: its state, status, claims and holders.                                                                                                                                                                                               |
| [`dflt_store`](#crowsnest.ghclaims.dflt_store)()                                        | This machine's claims, one JSON file per session id under `data_dir()/gh_claims/`: `{session_id, name, account, link, home, cwd, claims: {key: {url, state, at, until, ...}}}`.                                                                                       |
| [`gh_api`](#crowsnest.ghclaims.gh_api)(method, path[, body])                        | `gh api` as JSON.                                                                                                                                                                                                                                                     |
| [`holders`](#crowsnest.ghclaims.holders)(claims, \*[, status, category, ...])        | Who holds the issue, first-come first: each live claim; else, when the status says someone has it (`category` `started`, or by name), no claim still marked claimed explains it, and the issue changed within `stale_after` hours, one `{'session': '', 'why': ...}`. |
| [`local_claims`](#crowsnest.ghclaims.local_claims)([store, now])                          | Every claim this machine's sessions made, newest first: each entry with its session's `session_id`, `name`, `account`, `link`, its `target` (URL) and `live`.                                                                                                         |
| [`may_post`](#crowsnest.ghclaims.may_post)(repo, \*[, repos, never])                  | Whether a claim may be posted on `repo`: a `repos` pattern matches it and no `never` pattern does (`fnmatch`, case-insensitive).                                                                                                                                      |
| [`parse_body`](#crowsnest.ghclaims.parse_body)(body)                                    | The claim a comment's body carries, or `None`: the marker must be its last line, so a comment that quotes or discusses one is not a claim.                                                                                                                            |
| [`parse_target`](#crowsnest.ghclaims.parse_target)(text)                                  | An issue or PR from its URL or `owner/name#N`.                                                                                                                                                                                                                        |
| [`recover`](#crowsnest.ghclaims.recover)(session_id, \*, homes)                      | The session a public claim names: its transcript under one of `homes` and its claude.ai link (`''` when it ran without Remote Control).                                                                                                                               |
| [`release`](#crowsnest.ghclaims.release)(target, me, \*[, gh, store, ...])           | Release `me`'s claim on `target`: its comment says *released*, and a status the claim set goes back to `Todo` when it still reads `In progress`, the issue is open, and nobody else holds it (`In review`, a closed issue, or another holder's status is left alone). |
| [`release_all`](#crowsnest.ghclaims.release_all)(me, \*[, gh, store, deadline, ...])     | Release every claim `me` still marks claimed by this machine's record, lapsed ones too (their comment and status are still on GitHub).                                                                                                                                |
| [`render`](#crowsnest.ghclaims.render)(doc, \*, private[, who, resolver])           | The comment for `doc` (`session`, `state`, `at`, `until`).                                                                                                                                                                                                            |
| [`resolver_url`](#crowsnest.ghclaims.resolver_url)(template, session_id)                  | The resolver's URL for `session_id`, or `''` when `template` is not an https URL with `{session}` (and nothing that could break out of a markdown link).                                                                                                              |
| [`session_cards`](#crowsnest.ghclaims.session_cards)([store, status, now])                 | One card per session in this machine's claim record, keyed by session id: what the resolver page (`page_server`'s `/claims/<id>`) shows when someone follows a claim comment's "who is this?" link.                                                                   |
| [`tick`](#crowsnest.ghclaims.tick)(alive, \*[, renew_within, hours, repos, ...])  | Keep this machine's claims true, so no session has to remember to.                                                                                                                                                                                                    |

### Classes

| [`Claim`](#crowsnest.ghclaims.Claim)(session, state, at, until[, ...])   | One session's claim, as its comment says it.   |
|--------------------------------------------------------------------------------------------|------------------------------------------------|
| [`Target`](#crowsnest.ghclaims.Target)(owner, name, number[, kind])       | One issue or pull request.                     |

### Exceptions

| [`ClaimHeld`](#crowsnest.ghclaims.ClaimHeld)(message, holder)   | Another session (or the issue's status) holds the target; `holder` says who.   |
|-------------------------------------------------------------------------------|--------------------------------------------------------------------------------|
| [`ForgeError`](#crowsnest.ghclaims.ForgeError)                   | GitHub could not be read or written: `gh` failed, timed out or said nonsense.  |
| [`NotOpen`](#crowsnest.ghclaims.NotOpen)                      | The issue or PR is closed (or merged): there is nothing to claim.              |

### *class* crowsnest.ghclaims.Claim(session, state, at, until, comment_id=0, comment_url='')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One session’s claim, as its comment says it.

#### as_dict()

The claim as a plain dict.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

#### live(now)

Whether the claim is still held at `now`: claimed, and its `until` has not passed.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### *exception* crowsnest.ghclaims.ClaimHeld(message, holder)

Bases: [`RuntimeError`](https://docs.python.org/3/builtins/exceptions.html#RuntimeError)

Another session (or the issue’s status) holds the target; `holder` says who.

### *exception* crowsnest.ghclaims.ForgeError

Bases: [`RuntimeError`](https://docs.python.org/3/builtins/exceptions.html#RuntimeError)

GitHub could not be read or written: `gh` failed, timed out or said nonsense.

### *exception* crowsnest.ghclaims.NotOpen

Bases: [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

The issue or PR is closed (or merged): there is nothing to claim.

### *class* crowsnest.ghclaims.Target(owner, name, number, kind='issues')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One issue or pull request.

#### *property* key *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

an issue and a PR share
numbers, and GitHub names are case-insensitive.

```pycon
>>> parse_target('https://github.com/O/R/pull/7').key == parse_target('o/r#7').key
True
```

* **Type:**
  The one name this machine’s record files it under

#### *property* ref *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

`owner/name#N`.

#### *property* repo *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

`owner/name`.

#### *property* url *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The target’s GitHub URL.

### crowsnest.ghclaims.claim(target, me, \*, repos=(), never=(), hours=24.0, take_over=False, resolver='', gh=<function gh_api>, store=None, now=None)

Claim `target` for the session `me` (`session_id`, `name`, `account`,
`link`). Renews a live claim it already holds.

Raises [`ClaimHeld`](#crowsnest.ghclaims.ClaimHeld) when another session holds a live claim, here or on
GitHub, or the issue’s status says someone has it and no claim says who
(`take_over` claims anyway, only on the owner’s word, and marks the other claims
taken over). GitHub is read wherever it can be; it is written only on a repository
whose canonical name the patterns allow. Elsewhere the claim is kept on this
machine (`posted: False`), and a GitHub that cannot be read there is reported
(`checked: False`), not fatal. Raises [`ForgeError`](#crowsnest.ghclaims.ForgeError) when a repository it may
post on cannot be read or written.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.ghclaims.claims_in(comments, `*`, author=None)

Each session’s latest claim among `comments` (GitHub’s issue-comment dicts),
oldest comment first. With `author`, only that login’s comments count.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Claim`](#crowsnest.ghclaims.Claim)]

### crowsnest.ghclaims.claims_on(target, \*, gh=<function gh_api>, author=None, stale_after=24.0, now=None)

What GitHub says about `target`: its state, status, claims and holders. Only
`author`’s comments are claims (the authenticated login when not given).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.ghclaims.dflt_store()

This machine’s claims, one JSON file per session id under `data_dir()/gh_claims/`:
`{session_id, name, account, link, home, cwd, claims: {key: {url, state, at, until, ...}}}`.

### crowsnest.ghclaims.gh_api(method, path, body=None)

`gh api` as JSON. Raises [`ForgeError`](#crowsnest.ghclaims.ForgeError) with gh’s last line when it fails,
times out or prints something that is not JSON. A `GET` of comments is read whole.

### crowsnest.ghclaims.holders(claims, `*`, status=None, category=None, state='open', updated_at='', stale_after=24.0, now=None)

Who holds the issue, first-come first: each live claim; else, when the status
says someone has it (`category` `started`, or by name), no claim still marked
claimed explains it, and the issue changed within `stale_after` hours, one
`{'session': '', 'why': ...}`. A closed issue is held by nobody.

```pycon
>>> t = datetime(2026, 12, 4, tzinfo=timezone.utc)
>>> c = Claim('a', 'claimed', '2026-12-04T00:00:00Z', '2026-12-05T00:00:00Z', 1)
>>> [h['session'] for h in holders([c], now=t)]
['a']
>>> holders([], status='In progress', now=t)[0]['why']
'status In progress, no claim says who'
>>> holders([c], state='closed', now=t)
[]
>>> holders([], status='In progress', updated_at='2026-11-01T00:00:00Z', now=t)
[]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### crowsnest.ghclaims.local_claims(store=None, `*`, now=None)

Every claim this machine’s sessions made, newest first: each entry with its
session’s `session_id`, `name`, `account`, `link`, its `target` (URL) and
`live`. An unreadable document is skipped.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.ghclaims.may_post(repo, `*`, repos=(), never=())

Whether a claim may be posted on `repo`: a `repos` pattern matches it and no
`never` pattern does (`fnmatch`, case-insensitive). No `repos`: nowhere.

```pycon
>>> may_post('me/app', repos=['me/*'], never=['me/shared'])
True
>>> may_post('me/shared', repos=['me/*'], never=['me/shared'])
False
>>> may_post('me/app')
False
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.ghclaims.parse_body(body)

The claim a comment’s body carries, or `None`: the marker must be its last line,
so a comment that quotes or discusses one is not a claim.

```pycon
>>> parse_body('nothing here') is None
True
>>> parse_body('<!-- crowsnest-claim {"v": 1, "session": "x", "state": "claimed"} -->')['state']
'claimed'
>>> parse_body('```\n<!-- crowsnest-claim {"session": "x"} -->\n```') is None
True
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.ghclaims.parse_target(text)

An issue or PR from its URL or `owner/name#N`.

```pycon
>>> parse_target('https://github.com/o/r/pull/7#issuecomment-1').url
'https://github.com/o/r/pull/7'
>>> parse_target('o/r#12').ref
'o/r#12'
```

* **Return type:**
  [`Target`](#crowsnest.ghclaims.Target)

### crowsnest.ghclaims.recover(session_id, `*`, homes)

The session a public claim names: its transcript under one of `homes` and its
claude.ai link (`''` when it ran without Remote Control). Raises `KeyError` when
no home here has it: try the machine and account it ran on.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.ghclaims.release(target, me, \*, gh=<function gh_api>, store=None, reset_status=True, resolver='', now=None)

Release `me`’s claim on `target`: its comment says *released*, and a status
the claim set goes back to `Todo` when it still reads `In progress`, the issue
is open, and nobody else holds it (`In review`, a closed issue, or another
holder’s status is left alone). Reads GitHub for `me`’s claim unless this
machine’s record says it was never posted.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.ghclaims.release_all(me, \*, gh=<function gh_api>, store=None, deadline=90.0, resolver='', now=None)

Release every claim `me` still marks claimed by this machine’s record, lapsed
ones too (their comment and status are still on GitHub). One failing is reported in
its entry (`error`) and never stops the others; past `deadline` seconds the rest
are reported as skipped. Never raises.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.ghclaims.render(doc, `*`, private, who=None, resolver='')

The comment for `doc` (`session`, `state`, `at`, `until`).

On a private repository `who` (`name`, `account`, `link`) is shown; on a
public one nothing but the session id is, whatever `who` holds. `resolver` (a URL
with `{session}`, [`resolver_url()`](#crowsnest.ghclaims.resolver_url)) adds a “who is this?” link beside the id on
both: the page it opens is behind the owner’s login, so it names nothing here.

```pycon
>>> b = render({'session': 'sess-1', 'state': 'claimed', 'at': 'a', 'until': 'u'},
...            private=False, who={'name': 'fixer'},
...            resolver='https://example.org/claims/{session}')
>>> 'https://example.org/claims/sess-1' in b, 'fixer' in b
(True, False)
```

```pycon
>>> b = render({'session': 's', 'state': 'claimed', 'at': 'a', 'until': 'u'},
...            private=True, who={'name': 'fixer', 'account': 'iqc',
...                               'link': 'https://claude.ai/code/session_1'})
>>> 'fixer' in b and 'session_1' in b
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.ghclaims.resolver_url(template, session_id)

The resolver’s URL for `session_id`, or `''` when `template` is not an https
URL with `{session}` (and nothing that could break out of a markdown link).

```pycon
>>> resolver_url('https://example.org/claims/{session}', 'abc-1')
'https://example.org/claims/abc-1'
>>> resolver_url('http://example.org/{session}', 'abc-1'), resolver_url('https://x/', 'a')
('', '')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.ghclaims.session_cards(store=None, `*`, status=None, now=None)

One card per session in this machine’s claim record, keyed by session id: what the
resolver page (`page_server`’s `/claims/<id>`) shows when someone follows a claim
comment’s “who is this?” link.

`status` maps the ids of this machine’s live sessions to their registry status;
a session not in it has ended, and its card says how to resume it. A card holds the
session’s name, account, claude.ai link, Claude home, working directory and its
claims (each with its issue URL and state), never transcript text. Cards go only to
the owner’s own server, behind their login: they name the session, which a public
comment never does. An unreadable record is skipped.

```pycon
>>> store = {'sess-1': {'name': 'fixer', 'claims': {'o/r#1': {
...     'url': 'https://github.com/o/r/issues/1', 'state': 'claimed',
...     'at': '2026-12-08T10:00:00Z', 'until': '2099-01-01T00:00:00Z'}}}}
>>> card = session_cards(store, status={'sess-1': 'busy'})['sess-1']
>>> card['name'], card['live'], card['status'], card['claims'][0]['live']
('fixer', True, 'busy', True)
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.ghclaims.tick(alive, \*, renew_within=12.0, hours=24.0, repos=(), never=(), gh=<function gh_api>, store=None, keep_days=7, resolver='', now=None)

Keep this machine’s claims true, so no session has to remember to. A claim still
marked claimed whose session is not in `alive` (this machine’s live session ids)
has ended (closed, reaped, crashed) and is released, lapsed or not. A live one of a
session in `alive` is renewed once its `until` is within `renew_within` hours.
Entries released or lapsed more than `keep_days` ago are dropped. Returns
`{renewed, released, lost, errors}`; one claim failing never stops the others.

A session blocked on the owner takes no turns and could not renew itself; the
timer does it. `alive` must be read, not guessed: a caller that cannot read the
registry must not call this, or every claim here is released.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
