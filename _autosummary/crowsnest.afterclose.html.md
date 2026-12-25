# crowsnest.afterclose

After a waited-on issue closes, tell the sessions that were waiting on it (#215).

A session that waits on a person writes what it waits for in its ledger’s `open
questions`, and usually names the issue. When that issue closes, nothing tells the session:
it sits idle on work that is free. [`tick()`](#crowsnest.afterclose.tick) closes that gap, one step per call:

1. Read what each live session of this machine waits on: the issues and pull requests its
   *own* ledger names under `open questions`, or in a `state` that says it is blocked or
   waiting ([`waits_of()`](#crowsnest.afterclose.waits_of)). A state that says what it is working on is no wait, nor is a
   line that says nothing is asked, reports finished work or lists follow-ups.
2. Look each one up in [`crowsnest.refstate`](crowsnest.refstate.html.md#module-crowsnest.refstate)’s store. One that is open is remembered as
   *seen open*. One that is closed now, and was seen open for this session before, is due. An
   issue that was closed already when the session first named it is never due, so an old
   mention says nothing.
3. Tell each idle session once, in one message, about everything due to it: which reference
   closed and when, and its own ledger line. A session that is busy, waits on a prompt, or
   does not accept messages is not told now; what it is owed stays remembered and the next
   tick tries again. A close that was told is remembered by its time, for a while also once
   its line is gone, and only a later close is news: an older listing that says *open* once
   more, or an older close, is not.
4. A session that ended while it waited cannot be told. When what it waited for closes, and
   its ledger is still its own and still names it, a *brief* says so: a text that somebody
   who knows nothing of the session can start from ([`brief()`](#crowsnest.afterclose.brief)). It is only listed, for
   as long as that holds (at most `KEEP_DAYS` after the session was last seen): it is
   sent to nobody and starts nothing. A session that lives again is told itself.

A wrong or repeated notice costs more than a missed one: a session acts on what it is sent.
So a notice carries no words of anybody else, no title, comment, command output or list of
what else the close freed (all of which strangers can write on a public repository), only
the session’s own references, times and line, cleaned of credentials. `ol unblocks <ref>`
answers what a close freed.

**Nothing is told unless asked** (`tell_them`, `crowsnest after-close --tell`), and nothing
is remembered either: without it a tick only reports. Nothing schedules it.

Seams of [`tick()`](#crowsnest.afterclose.tick): `ledger_of=` (`(name) -> fields`), `repo_of=` (`(cwd) ->
url`), `resume_of=` (`(session) -> shell line`), `ref_state=` (`(url) -> {state, closed_at} | None`), `not_now=` (`(session)
-> why it cannot be told now`), `tell=` (`(session, text) -> Any`, raising to refuse)
and `store=` (a `MutableMapping` by session id, by default one JSON file each under
`<data dir>/after-close/`).

### Functions

| [`brief`](#crowsnest.afterclose.brief)(session, due, \*[, resume, state])        | What somebody who takes up an ended session's work needs, as Markdown: `due` rows are as [`notice()`](#crowsnest.afterclose.notice) takes them, `resume` the shell line that brings it back (none: its folder is gone), `state` what its ledger says of the whole.   |
|--------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`dflt_store`](#crowsnest.afterclose.dflt_store)([root])                              | One JSON file per session id under `root` (default `<data dir>/after-close`).                                                                                                                                                                                                       |
| [`dflt_tell`](#crowsnest.afterclose.dflt_tell)(session, text)                        | Post `text` to an idle session that accepts messages; raises for any other.                                                                                                                                                                                                         |
| [`ended`](#crowsnest.afterclose.ended)(store, \*, live[, now])                   | The sessions `store` remembers a wait of that ended over `ENDED_S` and under `KEEP_DAYS` ago, as far as it holds them (name, folder, transcript).                                                                                                                                   |
| [`not_now`](#crowsnest.afterclose.not_now)(session)                                | Why `session` cannot be told now, or `''`: it is busy or waiting, or its home does not accept messages (they would wait for its person, or expire unread).                                                                                                                          |
| [`notice`](#crowsnest.afterclose.notice)(due)                                     | The message for one session: `due` rows are `{url, state, closed_at, line}`.                                                                                                                                                                                                        |
| [`repo_then`](#crowsnest.afterclose.repo_then)(store[, repo_of])                     | `repo_of`, which for a folder that is gone gives the repository `store` remembers it was of: a ledger's `#1` still says which issue.                                                                                                                                                |
| [`repos_named`](#crowsnest.afterclose.repos_named)(sessions, \*[, ledger_of, repo_of]) | Every `owner/repo` the sessions wait on something in, to refresh before a tick.                                                                                                                                                                                                     |
| [`tick`](#crowsnest.afterclose.tick)(sessions, \*, ref_state[, tell_them, ...]) | One look at what every session waits on; `{"waiting", "due"}`, with `briefs` when there are any.                                                                                                                                                                                    |
| [`waits_of`](#crowsnest.afterclose.waits_of)(fields, \*[, repo_url, loosely])       | `{url: the ledger line that names it}` for what a ledger's fields say is waited on; `loosely`, also for what only reads as if it is (`_ASKS`).                                                                                                                                      |

### crowsnest.afterclose.brief(session, due, `*`, resume='', state='')

What somebody who takes up an ended session’s work needs, as Markdown: `due` rows
are as [`notice()`](#crowsnest.afterclose.notice) takes them, `resume` the shell line that brings it back (none:
its folder is gone), `state` what its ledger says of the whole.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.afterclose.dflt_store(root=None)

One JSON file per session id under `root` (default `<data dir>/after-close`).

* **Return type:**
  [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.afterclose.dflt_tell(session, text)

Post `text` to an idle session that accepts messages; raises for any other.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.afterclose.ended(store, `*`, live, now=None)

The sessions `store` remembers a wait of that ended over `ENDED_S` and under
`KEEP_DAYS` ago, as far as it holds them (name, folder, transcript). None that is
in `live`, or whose name is: that one has the ledger now, or will at its first stop.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`LiveSession`](crowsnest.registry.html.md#crowsnest.registry.LiveSession)]

### crowsnest.afterclose.not_now(session)

Why `session` cannot be told now, or `''`: it is busy or waiting, or its home does
not accept messages (they would wait for its person, or expire unread).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.afterclose.notice(due)

The message for one session: `due` rows are `{url, state, closed_at, line}`.

```pycon
>>> print(notice([{'url': 'https://github.com/o/r/issues/1', 'state': 'closed',
...                'closed_at': '2026-02-01T10:00:00Z', 'line': 'rotate the key (o/r#1)'}]))
Closed since your ledger named it as something you wait on:
- o/r#1: closed 2026-02-01T10:00:00Z. https://github.com/o/r/issues/1
  Your line: "rotate the key (o/r#1)"
Closed does not say how it ended: read it first. If it frees your work, carry on within what you were already asked to do. Then update your ledger's open questions.
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.afterclose.repo_then(store, repo_of=<function \_repo>)

`repo_of`, which for a folder that is gone gives the repository `store` remembers
it was of: a ledger’s `#1` still says which issue.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.afterclose.repos_named(sessions, \*, ledger_of=<function \_ledger>, repo_of=<function \_repo>)

Every `owner/repo` the sessions wait on something in, to refresh before a tick. A
ledger that cannot be read names none, and stops nobody else’s.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.afterclose.tick(sessions, \*, ref_state, tell_them=False, ledger_of=<function \_ledger>, repo_of=<function \_repo>, not_now=<function not_now>, tell=<function dflt_tell>, resume_of=<function \_resume_line>, store=None, now=None)

One look at what every session waits on; `{"waiting", "due"}`, with `briefs`
when there are any.

`waiting`: `{session, session_id, url, state}` for each reference a session waits on
that is not due (`state` `unknown` when the store does not know it). `due`:
`{session, session_id, refs, result}` per session owed a notice, with `result`
`told`, `not told` (without `tell_them`) or `later: <why>`. `briefs`:
`{session, session_id, refs, text}` per ended session whose wait is over, the same on
every run for as long as that holds.

With `tell_them` a notice is recorded as given just before it is posted, and taken back
when the post is refused: a second tick never repeats one, and a refusal loses none. One
that cannot be recorded is not posted, and one session’s failure never stops the rest.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.afterclose.waits_of(fields, `*`, repo_url='', loosely=False)

`{url: the ledger line that names it}` for what a ledger’s fields say is waited on;
`loosely`, also for what only reads as if it is (`_ASKS`).

```pycon
>>> fields = {'state': 'working on o/r#9', 'open_questions':
...           '- squash o/r#1 or rebase?' + chr(10) + '- none. Follow-ups: o/r#2'}
>>> waits_of(fields)
{'https://github.com/o/r/issues/1': 'squash o/r#1 or rebase?'}
>>> list(waits_of({'state': 'blocked: #7 needs a key'}, repo_url='https://github.com/o/r'))
['https://github.com/o/r/issues/7']
>>> list(waits_of({'state': 'idle, waiting on o/r#1'}, loosely=True))
['https://github.com/o/r/issues/1']
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]
