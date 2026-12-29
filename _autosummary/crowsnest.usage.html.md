# crowsnest.usage

Read the weekly usage a token burn paces on, from the status-line log (#207).

A status-line script appends one JSON line to `<usage_dir>/<profile>.jsonl` whenever the
reading changes, and keeps the latest in `<profile>.json`:

```default
{"t": "2026-11-22 08:44:12", "rate_limits": {"seven_day": {"used_percentage": 25, "resets_at": 1795478400}}}
```

`t` is local time, `resets_at` epoch seconds. The profile names an *account*, not a
machine. Only `seven_day` has ever been logged; `five_hour` is reported when present,
and said to be absent when not. `crowsnest usage --snippet` prints the logger.

Two traps the reader handles, both seen in past burns:

- **Flapping.** Sessions render the status line from payloads of different ages, so the
  raw log interleaves stale readings, up to ~18 points low. The current value is the max
  over the recent lines of the current week (the newest `resets_at`), never the last
  line alone.
- **Off-cycle reset.** A reading fell from 96 to 0 with `resets_at` unchanged, and stale
  highs may keep interleaving for days. The value of the new week is then the top of its slow
  climb, never the highest reading ([`crowsnest.usage_track`](crowsnest.usage_track.html.md#module-crowsnest.usage_track)). A run of `reset_confirm`
  readings at least `reset_drop` points below the max, *after* it, is taken as such a reset,
  and `reset_suspected` is set. Once the climb is within `reset_drop` of the old max
  nothing in the log tells the two apart, so a reset can be declared: `<profile>.reset.json`
  beside the log, `{"reset_at": "2026-12-05 14:50"}` in local time. The week is then read
  from there on, is not `reset_suspected`, and the file counts for nothing once that week
  has ended.

The log only advances while a session of that profile renders its status line, so a stale
file looks like a flat curve: `Reading.age_min` says how old the newest line is.

A headless run carries the number too (#350): `probe` runs a no-tools `claude -p` call
and reads the `rate_limit_event` of its stream, so an unattended night need not wait for a
status line to render. The reading is appended to the log in the log’s own form, so
`read_usage`, `pace` and a burn see it like any other line.

Seams (keyword arguments): `usage_dir` (default `$CLAUDE_USAGE_DIR` or
`~/.local/state/claude-usage`), `window`, `max_age_h`, `reset_drop`,
`reset_floor`, `reset_confirm`, `now`; for `probe`: `runner` (`(argv, env) -> stdout`, default
a subprocess), `model`, `binary`, `timeout`.

### Module Attributes

| [`DFLT_USAGE_DIR`](#crowsnest.usage.DFLT_USAGE_DIR)     | The folder the logger writes, when `$CLAUDE_USAGE_DIR` does not say another.        |
|---------------------------------------------------------------------|-------------------------------------------------------------------------------------|
| [`DFLT_WINDOW`](#crowsnest.usage.DFLT_WINDOW)        | a few true readings may stand among many stale ones.                                |
| [`WEEK`](#crowsnest.usage.WEEK)               | How long the week is that ends at `resets_at`.                                      |
| [`DFLT_MAX_AGE_H`](#crowsnest.usage.DFLT_MAX_AGE_H)     | How much older than the newest line a line may be and still count, in hours.        |
| [`DFLT_RESET_DROP`](#crowsnest.usage.DFLT_RESET_DROP)    | A reading this many points under the max (and after it) is a candidate for a reset. |
| [`DFLT_RESET_FLOOR`](#crowsnest.usage.DFLT_RESET_FLOOR)   | the first low reading of a run has to be at or under this to count as one.          |
| [`DFLT_RESET_CONFIRM`](#crowsnest.usage.DFLT_RESET_CONFIRM) | How many such readings confirm an off-cycle reset.                                  |
| [`LOGGER_SNIPPET`](#crowsnest.usage.LOGGER_SNIPPET)     | The status-line block that writes the log.                                          |
| [`DFLT_WARN_PCT`](#crowsnest.usage.DFLT_WARN_PCT)      | The usage at which the account a session is spawned on is warned about (#298) ...   |
| [`DFLT_WARN_HOURS`](#crowsnest.usage.DFLT_WARN_HOURS)    |                                                                                     |
| [`DFLT_PROBE_MODEL`](#crowsnest.usage.DFLT_PROBE_MODEL)   | the smallest, since only the stream's rate-limit event matters.                     |
| [`DFLT_PROBE_TIMEOUT`](#crowsnest.usage.DFLT_PROBE_TIMEOUT) | Seconds a probe may take before it is given up on.                                  |

### Functions

| [`current`](#crowsnest.usage.current)(rows, \*[, reset_drop, reset_floor, ...])   | `(pct, reset_suspected, resets_at)` from parsed rows, oldest first (see the module docstring).                                                                                                                                                                           |
|------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`declared_reset`](#crowsnest.usage.declared_reset)(profile, \*[, usage_dir_])           | The off-cycle reset declared for `profile` (see the module docstring), `None` where there is none or it cannot be read.                                                                                                                                                  |
| [`default_profile`](#crowsnest.usage.default_profile)(\*[, usage_dir_, config, strict])   | The current account's profile: `$CLAUDE_PROFILE`, else the `[[homes]]` name of the running home, else the only log there is.                                                                                                                                             |
| [`format_line`](#crowsnest.usage.format_line)(d)                                      | `tw  seven_day=63%  five_hour=absent  resets_at=2026-11-24 09:00 (61h)  reading 4m old`.                                                                                                                                                                                 |
| [`parse_line`](#crowsnest.usage.parse_line)(line)                                    | One log line as `dict(t, pct, resets_at, five_hour)`, or `None` when it holds no weekly reading.                                                                                                                                                                         |
| [`parse_probe`](#crowsnest.usage.parse_probe)(stream)                                 | `{pct, resets_at, status}` from a `--output-format stream-json` stream.                                                                                                                                                                                                  |
| [`probe`](#crowsnest.usage.probe)(profile, \*[, home, usage_dir_, model, ...])  | Measure the weekly usage with a headless call, and (`record`) append it to the log (#350).                                                                                                                                                                               |
| [`profiles`](#crowsnest.usage.profiles)(\*[, usage_dir_])                          | The accounts this machine logs usage for.                                                                                                                                                                                                                                |
| [`read_all`](#crowsnest.usage.read_all)(\*\*kw)                                    | Every logged profile's reading, or the reason it has none (a string).                                                                                                                                                                                                    |
| [`read_usage`](#crowsnest.usage.read_usage)(profile, \*[, usage_dir_, window, ...])  | The current reading for `profile` from the last `window` log lines, at most `max_age_h` older than the newest; with a declared reset in force ([`declared_reset()`](#crowsnest.usage.declared_reset)), from every line since then and `max_age_h` before it. |
| [`spawn_note`](#crowsnest.usage.spawn_note)(readings, \*[, target, warn_pct, ...])   | `(line, warning)` for a spawn: every account's usage, and a warning on `target` (#298).                                                                                                                                                                                  |
| [`usage_dir`](#crowsnest.usage.usage_dir)([path])                                   | Where the logs are: `path`, else `$CLAUDE_USAGE_DIR`, else [`DFLT_USAGE_DIR`](#crowsnest.usage.DFLT_USAGE_DIR).                                                                                                                                              |

### Classes

| [`Reading`](#crowsnest.usage.Reading)(profile, pct, resets_at, t, age_min)   | The current weekly usage of one account, with how fresh and how trustworthy it is.   |
|-------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------|

### crowsnest.usage.DFLT_MAX_AGE_H *= 6.0*

How much older than the newest line a line may be and still count, in hours.

### crowsnest.usage.DFLT_PROBE_MODEL *= 'haiku'*

the smallest, since only the stream’s rate-limit event matters.

* **Type:**
  The model a probe asks

### crowsnest.usage.DFLT_PROBE_TIMEOUT *= 90.0*

Seconds a probe may take before it is given up on.

### crowsnest.usage.DFLT_RESET_CONFIRM *= 3*

How many such readings confirm an off-cycle reset.

### crowsnest.usage.DFLT_RESET_DROP *= 30.0*

A reading this many points under the max (and after it) is a candidate for a reset.

### crowsnest.usage.DFLT_RESET_FLOOR *= 20.0*

the first low reading of a run has to be at or
under this to count as one. Mid readings (52 among 82s) are another account’s lines
or stale payloads, not a reset.

* **Type:**
  A reset restarts the week near zero

### crowsnest.usage.DFLT_USAGE_DIR *= '~/.local/state/claude-usage'*

The folder the logger writes, when `$CLAUDE_USAGE_DIR` does not say another.

### crowsnest.usage.DFLT_WARN_HOURS *= 48.0*

… when it also has more than this many hours to its reset.

### crowsnest.usage.DFLT_WARN_PCT *= 75.0*

The usage at which the account a session is spawned on is warned about (#298) …

### crowsnest.usage.DFLT_WINDOW *= 1000*

a few
true readings may stand among many stale ones.

* **Type:**
  How many of the log’s last lines a reading looks at, within [`DFLT_MAX_AGE_H`](#crowsnest.usage.DFLT_MAX_AGE_H)

### crowsnest.usage.LOGGER_SNIPPET *= '# crowsnest usage logger: add to your status-line script, where $input is its JSON payload\\n# and PROFILE names the account this status line runs under (an account, not a machine).\\nPROFILE="${CLAUDE_PROFILE:-main}"\\n# the config dir this status line really runs under, recorded per line (#490): a reader\\n# drops lines whose home is not the profile\\'s, so a wrong label cannot mix accounts\\nHOME_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"\\nUSAGE_DIR="${CLAUDE_USAGE_DIR:-$HOME/.local/state/claude-usage}"\\nlimits=$(printf \\'%s\\' "$input" | jq -c \\'.rate_limits // empty\\')\\nif [ -n "$limits" ]; then\\n  mkdir -p "$USAGE_DIR"\\n  line=$(jq -nc --arg t "$(date \\'+%Y-%m-%d %H:%M:%S\\')" --arg h "$HOME_DIR" --argjson r "$limits" \\'{t:$t, home:$h, rate_limits:$r}\\')\\n  if [ "$line" != "$(cat "$USAGE_DIR/$PROFILE.json" 2>/dev/null)" ]; then\\n    printf \\'%s\\\\n\\' "$line" > "$USAGE_DIR/$PROFILE.json"\\n    printf \\'%s\\\\n\\' "$line" >> "$USAGE_DIR/$PROFILE.jsonl"\\n  fi\\nfi\\n'*

The status-line block that writes the log. `jq` reads the payload on stdin (the
status-line script’s own input) and `PROFILE` names the account.

### *class* crowsnest.usage.Reading(profile, pct, resets_at, t, age_min, reset_suspected=False, five_hour=None, lines=0, source='status_line')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The current weekly usage of one account, with how fresh and how trustworthy it is.

#### headroom_per_day(`*`, now=None)

Points left under 100 per remaining day: the account with more takes the work (#298).

`None` when the reset time is unknown, or past: the reading is then of the week
before, and says nothing of this one. A reset under an hour away counts as an hour.

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### hours_to_reset(`*`, now=None)

Hours from `now` (default: now) to the weekly reset, `None` when unknown.

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### line(`*`, now=None)

The one-line form ([`format_line()`](#crowsnest.usage.format_line)).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### to_dict(`*`, now=None)

The window as JSON-ready data: times as `YYYY-MM-DD HH:MM` text, with `hours_to_reset` and `headroom_per_day` as of `now`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.usage.WEEK *= datetime.timedelta(days=7)*

How long the week is that ends at `resets_at`.

### crowsnest.usage.current(rows, `*`, reset_drop=30.0, reset_floor=20.0, reset_confirm=3, stale_margin=3, reset_at=None, by=Climb(step=3.0, per_h=12.0, max_leap=10.0, rise_per_h=20.0, lost_min=30.0, confirm=3, confirm_min=10.0, jitter=10.0, low_gap_min=30.0, forget_h=12.0, restart=2.0))

`(pct, reset_suspected, resets_at)` from parsed rows, oldest first (see the module docstring).

Within the current week the truth only climbs, and stale lines read low, so the value
is the max. After an off-cycle reset it is what the new week has climbed to
([`crowsnest.usage_track.climb()`](crowsnest.usage_track.html.md#crowsnest.usage_track.climb)). That reset is `reset_at` where it was declared
and falls in the current week; else it is a run of `reset_confirm` readings
`reset_drop` below the max that come *after* it (low lines before the max are just the
climb), of values that were no stale dip before it, the first of which is at or under
`reset_floor`: a week restarts near zero, so a run of mid readings is another account’s
lines or stale payloads, not a reset; and the run does not fall back by more than half of
`reset_floor`, as a new week only climbs. Where the readings have no times the value is
the max of the later ones that are not old-week stale highs (within `stale_margin` of
the old max); erring high only makes a guard stop early.

```pycon
>>> rows = [dict(pct=p, resets_at=9, t=None, five_hour=None) for p in (40, 36, 41, 39)]
>>> current(rows)
(41, False, 9)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`float`](https://docs.python.org/3/builtins/functions.html#float), [`bool`](https://docs.python.org/3/builtins/functions.html#bool), [`int`](https://docs.python.org/3/builtins/functions.html#int) | [`None`](https://docs.python.org/3/builtins/constants.html#None)]

### crowsnest.usage.declared_reset(profile, `*`, usage_dir_=None)

The off-cycle reset declared for `profile` (see the module docstring), `None`
where there is none or it cannot be read.

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.usage.default_profile(`*`, usage_dir_=None, config=None, strict=False)

The current account’s profile: `$CLAUDE_PROFILE`, else the `[[homes]]` name of the
running home, else the only log there is. `ValueError` names the choices when none fits.

`strict` leaves out the last step, the guess: a probe measures the account this
process runs as, so it may only take the name the process itself states (#396).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.usage.format_line(d)

`tw  seven_day=63%  five_hour=absent  resets_at=2026-11-24 09:00 (61h)  reading 4m old`.

From a reading’s [`Reading.to_dict()`](#crowsnest.usage.Reading.to_dict), so a JSON-able result prints the same way.

```pycon
>>> format_line({'profile': 'tw', 'pct': 63.0, 'five_hour': None, 'resets_at': '2026-11-24 09:00',
...              'hours_to_reset': 61.0, 'age_min': 4.0, 'reset_suspected': False})
'tw  seven_day=63%  five_hour=absent  resets_at=2026-11-24 09:00 (61h)  reading 4m old'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.usage.parse_line(line)

One log line as `dict(t, pct, resets_at, five_hour)`, or `None` when it holds no weekly reading.

```pycon
>>> parse_line('{"t": "2026-11-22 08:44:12", "rate_limits": {"seven_day": {"used_percentage": 25, "resets_at": 5}}}')['pct']
25.0
>>> parse_line('not json') is None
True
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.usage.parse_probe(stream)

`{pct, resets_at, status}` from a `--output-format stream-json` stream.

`pct` is in points (the event’s `utilization` is 0 to 1), `resets_at` epoch seconds.
The newest `rate_limit_event` that carries a `seven_day` window wins.
`ValueError` when the stream holds none.

```pycon
>>> ev = {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"seven_day":
...       {"utilization": 0.59, "resetsAt": 5, "status": "allowed"}}}}
>>> parse_probe(json.dumps(ev))
{'pct': 59.0, 'resets_at': 5, 'status': 'allowed'}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.usage.probe(profile, `*`, home=None, usage_dir_=None, model='haiku', binary=None, timeout=90.0, runner=None, now=None, record=True)

Measure the weekly usage with a headless call, and (`record`) append it to the log (#350).

Runs `claude -p` with no tools and no session file under the account `home` selects
(default: this process’s own), reads the stream’s `rate_limit_event` and returns it as a
[`Reading`](#crowsnest.usage.Reading) of age 0. A few hundred tokens a call. The utilization counts the whole
point, so a small run reads as an upper bound: no change means under one point.

* **Return type:**
  [`Reading`](#crowsnest.usage.Reading)

### crowsnest.usage.profiles(`*`, usage_dir_=None)

The accounts this machine logs usage for.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.usage.read_all(\*\*kw)

Every logged profile’s reading, or the reason it has none (a string).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Reading`](#crowsnest.usage.Reading) | [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.usage.read_usage(profile, `*`, usage_dir_=None, window=1000, max_age_h=6.0, reset_drop=30.0, reset_floor=20.0, reset_confirm=3, now=None, home=None, config=None)

The current reading for `profile` from the last `window` log lines, at most
`max_age_h` older than the newest; with a declared reset in force
([`declared_reset()`](#crowsnest.usage.declared_reset)), from every line since then and `max_age_h` before it.

`FileNotFoundError` names the fix when no log exists: no session of that account has
rendered the status line on this machine, or the logger is not installed
(`crowsnest usage --snippet`).

* **Return type:**
  [`Reading`](#crowsnest.usage.Reading)

### crowsnest.usage.spawn_note(readings, `*`, target=None, warn_pct=75.0, warn_hours=48.0)

`(line, warning)` for a spawn: every account’s usage, and a warning on `target` (#298).

`line` is `usage: tw 46% (55h to reset), iq 29% (77h to reset; more headroom)`, the
account with more headroom per remaining day marked. `warning` is non-empty when
`target` is past `warn_pct` with more than `warn_hours` left, and says which
account has room. An account whose week has reset since its reading is named as such,
and is never the one with more headroom: nothing says how much of the new week is
used. Both are `''` when there is nothing to compare.

```pycon
>>> a = dict(profile='tw', pct=85, hours_to_reset=60.0, headroom_per_day=6.0)
>>> b = dict(profile='iq', pct=9, hours_to_reset=60.0, headroom_per_day=36.4)
>>> line, warning = spawn_note([a, b], target='tw')
>>> line
'usage: tw 85% (60h to reset), iq 9% (60h to reset; more headroom)'
>>> warning.startswith('tw is at 85%')
True
>>> old = dict(profile='iq', pct=90, hours_to_reset=-3.0, headroom_per_day=None)
>>> spawn_note([a, old], target='tw')[0]
'usage: tw 85% (60h to reset), iq unknown (its week reset 3h ago, no reading of the new one)'
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.usage.usage_dir(path=None)

Where the logs are: `path`, else `$CLAUDE_USAGE_DIR`, else [`DFLT_USAGE_DIR`](#crowsnest.usage.DFLT_USAGE_DIR).

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)
