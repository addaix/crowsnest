# crowsnest.keep

Keep a session running: the lookout’s supervisor, one cheap tick at a time (#561).

A scheduler runs `crowsnest keep NAME` every minute or few. A tick costs a registry
read when all is well: no model, no transcript. It answers one question, *is a live
session of that name running here?*, from the registry and the pid being a running
`claude` ([`crowsnest.guard.claude_alive()`](crowsnest.guard.html.md#crowsnest.guard.claude_alive)), never from a tmux pane: a pane where
`claude` has exited to its shell is not a running lookout.

When it is not running, [`tick()`](#crowsnest.keep.tick) restarts it through `restart` (by default
[`crowsnest.tools.revive()`](crowsnest.tools.html.md#crowsnest.tools.revive): the last session of that name resumed, which keeps its
Remote Control link, else a fresh one), and paces itself:

- **backoff**: after the n-th try the next waits `first_wait * 2**(n-1)`, at most
  `max_wait`. The wait runs from every try, whether it seemed to work or not, so a
  session that comes up and dies at once is not restarted every minute;
- **one push** after `alert_after` tries, one when it gives up, and one when the
  session is back after either;
- **a stop**: after `give_up_after` tries it tries nothing more (`gave_up`) until
  [`reset()`](#crowsnest.keep.reset) or until the session is seen running again;
- **an outage ends** only when the session has run for `stable_after` since the last
  try: until then a session that dies again counts against the same outage.

Before a try, `login` is asked ([`crowsnest.login.login_status()`](crowsnest.login.html.md#crowsnest.login.login_status), #718). When Claude
Code says the account is not logged in, nothing is started and nothing is counted: one
push says so, and the next tick asks again, so the session comes back by itself once the
person has logged in. No answer is no reason to wait: the try goes on.

A machine runs one session of a name (spawn refuses a second). When the one of that name
runs in another account than the one kept (`elsewhere`, #788), nothing is started and
nothing is counted: the tick says which account, one push does too, and the session is
started once that one has ended.

A leftover tmux session with the same name blocks a restart (spawn refuses a name whose
tmux session exists). `set_aside` deals with it: by default
[`set_aside_pane()`](#crowsnest.keep.set_aside_pane) renames it `NAME-stale-<time>` (never kills it), and only when
it is older than `DFLT_STALE_PANE_S` and no `claude` process runs inside it, since
resuming beside a live one would put two processes on one conversation.

Its state is one JSON document per name (`data_dir()/keep/NAME.json`, [`dflt_store()`](#crowsnest.keep.dflt_store)):
`state` is `up`, `restarting`, `gave_up` or `off`, with `down_since`,
`tries`, `next_try`, `last_try`, `last_error`, `no_login` (why nothing is
started), `elsewhere` (the name was seen in another account: `why`, `at`, and per
`why` when that was `said` in the log and last so once `told` in a push)
and `warning`. The page reads it ([`down()`](#crowsnest.keep.down))
and says plainly when a kept session is not running. **The document is stored data**:
add a field only as optional.

### Module Attributes

| [`DFLT_FIRST_WAIT_S`](#crowsnest.keep.DFLT_FIRST_WAIT_S)   | The wait after the first failed try, and the longest wait between two tries.   |
|----------------------------------------------------------------------|--------------------------------------------------------------------------------|
| [`DFLT_ALERT_AFTER`](#crowsnest.keep.DFLT_ALERT_AFTER)    | The try after which the owner gets one push, and the one after which it stops. |
| [`DFLT_STABLE_AFTER_S`](#crowsnest.keep.DFLT_STABLE_AFTER_S) | How long a restarted session must run before its outage is over.               |
| [`DFLT_STALE_PANE_S`](#crowsnest.keep.DFLT_STALE_PANE_S)   | a slow start may still be registering in a younger one.                        |
| [`SAY_EVERY_S`](#crowsnest.keep.SAY_EVERY_S)         | How often the same news is worth another line in a scheduler's log.            |

### Functions

| [`cannot`](#crowsnest.keep.cannot)(name, why, \*, notify[, meant, store, ...])   | Say once that `name` is not kept because of a mistake in its settings (#743): a scheduler's error line is read by no one.   |
|-------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------|
| [`dflt_store`](#crowsnest.keep.dflt_store)([root])                                   | One JSON file per kept name under [`keep_dir()`](#crowsnest.keep.keep_dir).                              |
| [`down`](#crowsnest.keep.down)([store])                                        | Every kept session that is not running, oldest outage first: what the page says.                                            |
| [`keep_dir`](#crowsnest.keep.keep_dir)([root])                                     | Where the documents live: `root`, else `data_dir()/keep`.                                                                   |
| [`reset`](#crowsnest.keep.reset)(name, \*[, store, now])                        | Forget the tries, so the next tick tries again at once (after `gave_up`).                                                   |
| [`runs_elsewhere`](#crowsnest.keep.runs_elsewhere)(name, account)                        | What is said when `name` is running, but in another account than the one asked for.                                         |
| [`set_aside_pane`](#crowsnest.keep.set_aside_pane)(name, \*[, now, grace, claude_in])    | Rename a leftover tmux session called `name` out of a restart's way.                                                        |
| [`switch`](#crowsnest.keep.switch)(name, \*, on[, store, now])                   | Turn keeping `name` off (a session closed on purpose stays closed) or back on.                                              |
| [`tick`](#crowsnest.keep.tick)(name, \*, live, restart[, notify, ...])         | One look at `name`; the document it leaves, with `action` saying what it did.                                               |
| [`wait_after`](#crowsnest.keep.wait_after)(tries, \*[, first, most])                 | Seconds to wait after the `tries`-th try.                                                                                   |

### crowsnest.keep.DFLT_ALERT_AFTER *= 3*

The try after which the owner gets one push, and the one after which it stops.

### crowsnest.keep.DFLT_FIRST_WAIT_S *= 60.0*

The wait after the first failed try, and the longest wait between two tries.

### crowsnest.keep.DFLT_STABLE_AFTER_S *= 600.0*

How long a restarted session must run before its outage is over.

### crowsnest.keep.DFLT_STALE_PANE_S *= 300.0*

a slow start may
still be registering in a younger one.

* **Type:**
  How old a leftover tmux session must be before it is set aside

### crowsnest.keep.SAY_EVERY_S *= 3600.0*

How often the same news is worth another line in a scheduler’s log.

### crowsnest.keep.cannot(name, why, `*`, notify, meant=False, store=None, now=None, after=3600.0)

Say once that `name` is not kept because of a mistake in its settings (#743): a
scheduler’s error line is read by no one. Another mistake is said again, and so is
the same one after a tick that worked; a push that did not go out is tried again.

Only for a name that was kept before, or that the settings name (`meant`): not for
one mistyped in a shell. And only when no tick worked within `after` seconds: a
scheduler whose line says enough keeps it well while someone types a bare `keep`.
Never raises, since the mistake itself is about to be. Call it under the name’s lock.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.keep.dflt_store(root=None)

One JSON file per kept name under [`keep_dir()`](#crowsnest.keep.keep_dir).

* **Return type:**
  [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.keep.down(store=None)

Every kept session that is not running, oldest outage first: what the page says.
A session turned `off` is not down: it was closed on purpose.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.keep.keep_dir(root=None)

Where the documents live: `root`, else `data_dir()/keep`.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.keep.reset(name, `*`, store=None, now=None)

Forget the tries, so the next tick tries again at once (after `gave_up`).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.keep.runs_elsewhere(name, account)

What is said when `name` is running, but in another account than the one asked for.

```pycon
>>> print(runs_elsewhere("lookout", "work"))
lookout is running in the account 'work', and a machine runs one session of a name: nothing was started.
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.keep.set_aside_pane(name, `*`, now=None, grace=300.0, claude_in=None)

Rename a leftover tmux session called `name` out of a restart’s way.

`''` when there is none (or no tmux). Raises `ValueError` when it must stay: it
is younger than `grace` seconds (a start may still be registering), or a
`claude` process runs in one of its panes (`claude_in`, default
`_claude_under()`), whatever the registry says. Never kills anything.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.keep.switch(name, `*`, on, store=None, now=None)

Turn keeping `name` off (a session closed on purpose stays closed) or back on.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.keep.tick(name, \*, live, restart, notify=<function <lambda>>, set_aside=<function <lambda>>, elsewhere=None, login=None, store=None, now=None, first_wait=60.0, max_wait=1800.0, alert_after=3, give_up_after=8, stable_after=600.0)

One look at `name`; the document it leaves, with `action` saying what it did.

`live(name)` is the running session (an object with `pid` and
`session_url`), or `None`. `restart(name)` brings it back and returns
[`crowsnest.tools.revive()`](crowsnest.tools.html.md#crowsnest.tools.revive)’s answer (`action` `resumed`, `fresh` or
`alive` with a `pid` is a start; anything else, or raising, a failure).
`set_aside(name)` clears a leftover pane: `''` when there was none, the new name
when one was moved, or raises `ValueError` saying why it must not be (a `claude`
still runs in it), which counts as a failed try. `notify(title, body)` pushes.
`elsewhere(name)` says that the name runs in another account of this machine
([`runs_elsewhere()`](#crowsnest.keep.runs_elsewhere); `""`: it does not), asked only when `live` finds none.
`login()` is [`crowsnest.login.login_status()`](crowsnest.login.html.md#crowsnest.login.login_status)’s answer, asked only before a try
(`None`: never).

`action` is `alive`, `off`, `waiting` (backing off), `elsewhere`, `no_login`,
`gave_up`, `restarted` or `failed`. `news` is whether it is worth a line in a
log: not when all is well, and the same thing again only every [`SAY_EVERY_S`](#crowsnest.keep.SAY_EVERY_S).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.keep.wait_after(tries, `*`, first=60.0, most=1800.0)

Seconds to wait after the `tries`-th try.

```pycon
>>> [wait_after(n, first=60, most=600) for n in (1, 2, 3, 4, 5, 9)]
[60, 120, 240, 480, 600, 600]
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)
