# crowsnest.pace

Hold the weekly usage to an even line, pausing and resuming lanes (#249).

A token burn spends the week’s allowance on purpose, and a burn that races ahead of the
clock hits the limit with days left. `crowsnest pace` is the script that watches
(no model): per account it reads the usage ([`crowsnest.usage`](crowsnest.usage.html.md#module-crowsnest.usage)), computes the even
line from the week’s start to `resets_at`, and says whether the account is over or under
it. With `[pace] act = "apply"` it also acts:

1. **Over its line** (`ahead` points): every idle *lane* of that account (a live session of
   its home whose name matches `[pace] lanes`) gets a “land what is landable, write a
   `resume from` line in your ledger, stop” message, through [`crowsnest.switchboard.tell()`](crowsnest.switchboard.html.md#crowsnest.switchboard.tell).
   A busy or waiting lane is never interrupted: it is tried again on the next run.
2. **The paused lanes are kept** in `<data dir>/pace/paused.json`, per account.
3. **Back under the line** (`resume` points), or after the reset (the `resets_at` changed),
   each paused lane gets “resume from your ledger’s resume line”. An account with room may take
   new lanes meanwhile: the report says which accounts are under their line.

Report-only by default. A reading older than `STALE_MINUTES` is reported and never acted on:
the log advances only while a session of that account renders its status line.

Seams (keyword arguments of [`tick()`](#crowsnest.pace.tick)): `readings` (the usage readings), `lanes_of`
(an account’s live lanes), `tell` (`(session, text) -> None`, raising on refusal),
`store_dir` and `now`.

### Module Attributes

| [`PAUSE_MESSAGE`](#crowsnest.pace.PAUSE_MESSAGE)   | only it knows it.                                                      |
|------------------------------------------------------------------|------------------------------------------------------------------------|
| [`RESUME_MESSAGE`](#crowsnest.pace.RESUME_MESSAGE)  | What a paused lane is told when the account has room again.            |
| [`STALE_MINUTES`](#crowsnest.pace.STALE_MINUTES)   | A reading older than this many minutes is reported but never acted on. |

### Functions

| [`assess`](#crowsnest.pace.assess)(reading, now, \*, settings)             | One account against its line: `{profile, pct, line, over, state, stale}`.                      |
|-------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------|
| [`dflt_store_dir`](#crowsnest.pace.dflt_store_dir)()                               | Where the paused-lane list is kept: `<data dir>/pace`.                                         |
| [`even_line`](#crowsnest.pace.even_line)(resets_at, now, \*, settings)        | Usage the even line asks for at `now`: 0 at the week's start, `target - reserve` at the reset. |
| [`lanes_of`](#crowsnest.pace.lanes_of)(profile, \*, patterns[, config])      | The live sessions of `profile`'s home whose name matches one of `patterns`.                    |
| [`report_line`](#crowsnest.pace.report_line)(row)                               | One account's line: `tw  62% against a line of 50% (+12): over; paused 2, resumed 0`.          |
| [`tick`](#crowsnest.pace.tick)(\*[, settings, readings, lanes_for, ...]) | Assess every account once, and act on it when `settings.act == "apply"`.                       |

### crowsnest.pace.PAUSE_MESSAGE *= 'Pace guard: this account is over its even line for the week. Land what is landable, write a \`resume from:\` line in your ledger saying where to pick up, and stop.'*

only it knows it.

* **Type:**
  What a lane over its line is told. A lane writes its own resume point

### crowsnest.pace.RESUME_MESSAGE *= "Pace guard: this account is back under its line (or its week reset). Resume from your ledger's \`resume from:\` line."*

What a paused lane is told when the account has room again.

### crowsnest.pace.STALE_MINUTES *= 120.0*

A reading older than this many minutes is reported but never acted on.

### crowsnest.pace.assess(reading, now, `*`, settings)

One account against its line: `{profile, pct, line, over, state, stale}`.

`state` is `over` (`ahead` points or more over the line), `under` (`resume` or
more under it) or `on line`; `unknown` when the reading has no reset time.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.pace.dflt_store_dir()

Where the paused-lane list is kept: `<data dir>/pace`.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.pace.even_line(resets_at, now, `*`, settings)

Usage the even line asks for at `now`: 0 at the week’s start, `target - reserve` at the reset.

```pycon
>>> reset = datetime(2026, 12, 8, 12, 0)
>>> even_line(reset, reset - timedelta(hours=84), settings=PaceSettings())
45.0
>>> even_line(reset, reset + timedelta(hours=1), settings=PaceSettings())
90.0
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### crowsnest.pace.lanes_of(profile, `*`, patterns, config=None)

The live sessions of `profile`’s home whose name matches one of `patterns`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)

### crowsnest.pace.report_line(row)

One account’s line: `tw  62% against a line of 50% (+12): over; paused 2, resumed 0`.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.pace.tick(`*`, settings=None, readings=None, lanes_for=None, tell=None, store_dir=None, now=None, config=None)

Assess every account once, and act on it when `settings.act == "apply"`.

Returns `{"applied": bool, "accounts": [{..., "paused": [...], "resumed": [...],
"pending": {lane: why}}]}`. A lane already paused is not told again; a paused lane whose
session is gone is forgotten. Nothing is sent for a stale reading.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
