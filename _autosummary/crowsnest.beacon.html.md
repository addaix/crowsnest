# crowsnest.beacon

The resource guard’s figures as beaconry notices, copied to where they are read.

[beaconry](https://github.com/addaix/beaconry) keeps a machine’s monitoring notices
(what was said, which checks failed, their remedies) and answers “what did this machine
last say?” from its history. With `[guard] beacon = "<source>"` the guard’s tick hands
it three checks, memory, swap and disk, each failing exactly when the guard’s own
threshold is crossed ([`crowsnest.resources.crossed()`](crowsnest.resources.html.md#crowsnest.resources.crossed)), so beaconry records a notice
when one crosses, clears, or is still out at a reminder. Its sender only records: the
guard already pushes each crossing (`[guard] notify`), and the person must not get two
pushes for one.

`[guard] beacon_to = "[user@]host:path"` names the beaconry history folder of the
machine that reads it (another machine’s `~/.local/share/beaconry/history`): the
source’s notices are copied there, by the courier’s rsync: on a tick that recorded one,
on the first tick, when the destination changes, and after a copy that failed. A source’s first tick records a “monitoring is live” test notice, so it
is listed before anything crosses. Only the history travels: a silence or an
acknowledgement made on the reading machine stays there, and the guard’s push does not
read it.

`beaconry` is the `beacon` extra; without it the tick says so in its result and goes
on.

```pycon
>>> from crowsnest.config import GuardSettings
>>> s = GuardSettings(resources=True, swap_above_gb=8)
>>> got = {'memory': {'available_percent': 84.0, 'pressure': 1, 'swap_used': 13.2e9},
...        'disk': {'free_gb': 224.8, 'free_percent': 5.6}}
>>> for c in checks_of(got, {'swap': 'swap 13.2 GB used (> 8 GB)'}, s):
...     print(c['key'], c['status'], '|', c['value'])
memory ok | 84% available, pressure level 1
swap warn | 13.2 GB used
disk ok | 224.8 GB free (5.6%)
```

### Module Attributes

| [`FIGURES`](#crowsnest.beacon.FIGURES)           | The figures a beacon reports, in the order its checks are listed.       |
|--------------------------------------------------------------------|-------------------------------------------------------------------------|
| [`REMEDIES`](#crowsnest.beacon.REMEDIES)          | What a failing check suggests; a notice carries it to whoever reads it. |
| [`CRITICAL_PRESSURE`](#crowsnest.beacon.CRITICAL_PRESSURE) | that memory check is `crit`, not `warn`.                                |
| [`LEVEL`](#crowsnest.beacon.LEVEL)             | How much a failing check matters to beaconry, whatever its status.      |
| [`CHANNEL`](#crowsnest.beacon.CHANNEL)           | the guard pushed it, not beaconry.                                      |

### Functions

| [`checks_of`](#crowsnest.beacon.checks_of)(got, over, settings)                  | The beacon's checks for one reading: each figure `warn` when `over` (the guard's crossings) names it, with the guard's own words as its detail; memory at the critical pressure level is `crit`.   |
|--------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`publish`](#crowsnest.beacon.publish)(got, over, \*, source, settings[, ...]) | Record this reading as beaconry notices for `source` and copy them to `to`.                                                                                                                        |

### crowsnest.beacon.CHANNEL *= 'crowsnest-guard'*

the guard pushed it, not beaconry.

* **Type:**
  The beaconry channel name a recorded notice carries

### crowsnest.beacon.CRITICAL_PRESSURE *= 4*

that memory check is `crit`, not `warn`.

* **Type:**
  The pressure level macOS calls critical

### crowsnest.beacon.FIGURES *= ('memory', 'swap', 'disk')*

The figures a beacon reports, in the order its checks are listed.

### crowsnest.beacon.LEVEL *= 'needs-action'*

How much a failing check matters to beaconry, whatever its status. beaconry repeats a
*critical* check on every run until it is acknowledged, and an acknowledgement made
where the notices are read never comes back here: so every check is needs-action
(recorded once, reminded with backoff, resolved when it clears). Urgency is the
guard’s own push.

### crowsnest.beacon.REMEDIES *= {'disk': "See the guard's page for the disk's largest folders. Where \`agent-trash trim\` is scheduled the agents' bin clears itself, sooner while the disk is short.", 'memory': 'List finished sessions with \`crowsnest close --finished --all-homes\` and close them; quit apps and browser tabs that are not in use.', 'swap': 'Swap shrinks only as processes exit: close finished sessions (\`crowsnest close --finished --all-homes\`), quit large apps, and restart when convenient.'}*

What a failing check suggests; a notice carries it to whoever reads it.

### crowsnest.beacon.checks_of(got, over, settings)

The beacon’s checks for one reading: each figure `warn` when `over` (the
guard’s crossings) names it, with the guard’s own words as its detail; memory at the
critical pressure level is `crit`. A figure the guard does not watch (its threshold
is 0) is still listed, ok, with its value: the notice then shows it beside the others.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.beacon.publish(got, over, `*`, source, settings, to='', last=None, tick=None, test=None, send=None, copy=None, root=None)

Record this reading as beaconry notices for `source` and copy them to `to`.

`last` is the previous tick’s result. The history is copied when this tick recorded a
notice, when there is no `last` or it named another `to`, and when its copy failed
(`unsent`), so a failed copy is tried again next tick; a `last` that is not a
mapping (a damaged state) counts as none. `tick`/`test` default to beaconry’s
`tick()` and `send_test()`, `send` (beaconry’s
`notice -> (ok, error)`) to recording only, since the guard pushes; `copy` to
[`crowsnest.courier.dflt_copy()`](crowsnest.courier.html.md#crowsnest.courier.dflt_copy)’s for `to`, `root` to beaconry’s history
folder. Never raises: a failure is the result’s `error`.

Returns `{source, notice, to}`, `notice` being the id recorded this tick (`""`:
nothing new), plus `copied: true` when the history was copied, `unsent: true`
while a copy is owed, and `error` when something failed.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
