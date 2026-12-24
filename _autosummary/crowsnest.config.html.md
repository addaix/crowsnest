# crowsnest.config

The homes a roster covers, and the `claude` a spawn starts – what a config file says.

A *home* is a Claude Code config directory – the thing `claude_home()` returns – and
crowsnest reads one of them unless told otherwise. A person with two accounts on one
machine has two; a person who syncs a server’s `~/.claude` down with `xa sync` has a
third, whose registry pids belong to another machine. This module turns a small TOML file
into a list of [`Home`](#crowsnest.config.Home) records so that every reader can loop over them.

```toml
# ~/.config/crowsnest/config.toml
claude_bin = "claude-next"            # what `spawn` runs; default: this session's own

[[homes]]
name = "main"
path = "~/.claude"

[[homes]]
name = "iq"
path = "~/.claude-iq"

[[homes]]
name = "server"
path = "~/.cache/xa/remotes/server"   # a synced copy
remote = true                         # liveness by freshness, no pid check

[[homes]]
name = "mac"
path = "~/.cache/xa/remotes/mac"      # a mirror the Mac pushes (`xa push`)
liveness = "mirror"                   # alive while the mirror's stamp is fresh
```

The one other top-level setting is `claude_bin` ([`claude_bin_setting()`](#crowsnest.config.claude_bin_setting)), for a
machine whose Claude Code is not the `claude` a login shell finds first. **It goes
above the first** `[[homes]]`: TOML gives every key after a table header to that
table, so a `claude_bin` written at the bottom belongs to the last home and does
nothing. [`claude_bin_setting()`](#crowsnest.config.claude_bin_setting) refuses that arrangement rather than ignoring it.

The `[attention]` table ([`attention_settings()`](#crowsnest.config.attention_settings)) holds the hours the *Later*
presets land on and the ages at which something counts as stale or stuck
([`crowsnest.attention`](crowsnest.attention.html.md#module-crowsnest.attention)). Every key is optional; a key it does not know is an error.

```toml
[attention]
evening_hour = 18      # "this evening", local time
morning_hour = 9       # "tomorrow morning", local time
max_snoozes = 3        # put off this often, and Drop is offered first
stale_after = "24h"    # a number is hours; or "90m", "2d"
stuck_after = "6h"
```

The `[report]` table ([`report_settings()`](#crowsnest.config.report_settings)) names the ledger directory the report’s
rows are triaged from. The attention verbs and `crowsnest watch` read the same table, so
all three build a row the same way without a flag each ([`crowsnest.rows`](crowsnest.rows.html.md#module-crowsnest.rows)).

```toml
[report]
ledger_dir = "~/sync/crowsnest/ledger"   # absolute, or starting with ~
```

The `[publish]` table ([`publish_settings()`](#crowsnest.config.publish_settings)) says where `crowsnest publish` sends
the page: `to` (a local path or a `host:path`) or `command` ([`crowsnest.publish`](crowsnest.publish.html.md#module-crowsnest.publish)).

The `[ledgers]` table (`ledger_settings()`) says where `crowsnest publish` also
pushes this machine’s ledger folder, and the page each ledger can then be read at
([`crowsnest.ledger_mirror`](crowsnest.ledger_mirror.html.md#module-crowsnest.ledger_mirror)).

On Windows write paths in single quotes (`path = 'C:\Users\me\.claude'`): a TOML
double-quoted string treats a backslash as an escape.

`remote = true` is the one thing a home needs to say about itself: its pids cannot be
checked here, so a record counts as live while its status is fresh (`fresh_seconds`,
default one hour). A *mirror* (`liveness = "mirror"`, which implies `remote`) is a copy
the other machine pushes holding only its live sessions, with a stamp file saying when
([`crowsnest.registry.MIRROR_STAMP`](crowsnest.registry.html.md#crowsnest.registry.MIRROR_STAMP)): every record in it is live while the stamp is
fresh, however long a session has been idle. Reading crosses accounts and machines; messaging and spawning do not,
and nothing in this module pretends otherwise.

```pycon
>>> homes(path='/nonexistent-config-for-doctest')[0].name
'local'
```

### Module Attributes

| [`CLAUDE_BIN_KEY`](#crowsnest.config.CLAUDE_BIN_KEY)            | The top-level config key naming the command that starts a session.                        |
|----------------------------------------------------------------------------|-------------------------------------------------------------------------------------------|
| [`SPAWN_PERMISSION_MODE_KEY`](#crowsnest.config.SPAWN_PERMISSION_MODE_KEY) | The top-level config key naming the permission mode a spawned session starts in.          |
| [`CONFIG_ENV_VAR`](#crowsnest.config.CONFIG_ENV_VAR)            | Overrides the config file location outright.                                              |
| [`DFLT_FRESH_SECONDS`](#crowsnest.config.DFLT_FRESH_SECONDS)        | How recently a remote home's registry record must have changed to count as live.          |
| [`ATTENTION_KEY`](#crowsnest.config.ATTENTION_KEY)             | The config table holding the attention settings.                                          |
| [`REPORT_KEY`](#crowsnest.config.REPORT_KEY)                | The config table saying how the report's rows are built.                                  |
| [`PUBLISH_KEY`](#crowsnest.config.PUBLISH_KEY)               | The config table saying where `crowsnest publish` sends the page.                         |
| [`WATCH_KEY`](#crowsnest.config.WATCH_KEY)                 | The config table holding `crowsnest watch`'s selection (#141).                            |
| [`GUARD_KEY`](#crowsnest.config.GUARD_KEY)                 | The config table bounding how many sessions a machine runs, and how it sheds them (#171). |

### Functions

| [`attention_settings`](#crowsnest.config.attention_settings)(\*[, path])            | The config file's `[attention]` table, or the defaults when it has none.           |
|--------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------|
| [`claude_bin_setting`](#crowsnest.config.claude_bin_setting)(\*[, path])            | The `claude_bin` the config file names, or `''` when it names none.                |
| [`config_path`](#crowsnest.config.config_path)([path])                       | `path`, else `$CROWSNEST_CONFIG`, else `$XDG_CONFIG_HOME/crowsnest/config.toml`.   |
| [`configured_homes`](#crowsnest.config.configured_homes)(\*[, path])              | The homes the config file's `[[homes]]` entries name; `[]` when it names none.     |
| [`guard_settings`](#crowsnest.config.guard_settings)(\*[, path])                | The config file's `[guard]` table, or the defaults when it has none.               |
| [`homes`](#crowsnest.config.homes)(\*[, path])                         | The configured homes, or the default one when the config file names none.          |
| [`publish_settings`](#crowsnest.config.publish_settings)(\*[, path])              | The config file's `[publish]` table, or the defaults when it has none.             |
| [`report_settings`](#crowsnest.config.report_settings)(\*[, path])               | The config file's `[report]` table, or the defaults when it has none.              |
| [`root_bypass_ok_setting`](#crowsnest.config.root_bypass_ok_setting)(\*[, path])        | Whether the config file says the bypass flag works as root here (default `False`). |
| [`spawn_memory_max_setting`](#crowsnest.config.spawn_memory_max_setting)(\*[, path])      | The `spawn_memory_max` the config file names, or `None` when it names none.        |
| [`spawn_model_setting`](#crowsnest.config.spawn_model_setting)(\*[, path])           | The `spawn_model` the config file names, or `None` when it names none.             |
| [`spawn_permission_mode_setting`](#crowsnest.config.spawn_permission_mode_setting)(\*[, path]) | The `spawn_permission_mode` the config file names, or `None` when it names none.   |
| [`watch_settings`](#crowsnest.config.watch_settings)(\*[, path])                | The config file's `[watch]` table, or the defaults (everything) when it has none.  |

### Classes

| [`AttentionSettings`](#crowsnest.config.AttentionSettings)([evening_hour, ...])         | The `[attention]` table, validated.                                                                                                                                                                                                        |
|-------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`GuardSettings`](#crowsnest.config.GuardSettings)([protect, max_sessions, ...])    | The `[guard]` table, validated: the spawn gate, the reaper and the OOM tiers.                                                                                                                                                              |
| [`Home`](#crowsnest.config.Home)(name, path[, remote, fresh_seconds, ...]) | One Claude Code config directory to read, and how to judge liveness in it.                                                                                                                                                                 |
| [`PublishSettings`](#crowsnest.config.PublishSettings)([to, command, console, ...])   | The `[publish]` table, validated: where the page goes ([`crowsnest.publish`](crowsnest.publish.html.md#module-crowsnest.publish)).                                                                                       |
| [`ReportSettings`](#crowsnest.config.ReportSettings)([ledger_dir])                   | The `[report]` table, validated: how the report builds its rows, which the attention verbs and the watcher must build the same way ([`crowsnest.rows.RowContext`](crowsnest.rows.html.md#crowsnest.rows.RowContext)). |
| [`WatchSettings`](#crowsnest.config.WatchSettings)([kinds, mute, drop, keep])       | The `[watch]` table, validated: which kinds `crowsnest watch` prints (`None`: all) and which sessions it never mentions.                                                                                                                   |

### crowsnest.config.ATTENTION_KEY *= 'attention'*

The config table holding the attention settings.

### *class* crowsnest.config.AttentionSettings(evening_hour=18, morning_hour=9, max_snoozes=3, stale_after=datetime.timedelta(days=1), stuck_after=datetime.timedelta(seconds=21600))

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The `[attention]` table, validated. Every field has the default the research suggests.

```pycon
>>> AttentionSettings().evening_hour
18
>>> AttentionSettings(morning_hour=24)
Traceback (most recent call last):
  ...
ValueError: morning_hour must be a whole hour from 0 to 23, not 24
```

### crowsnest.config.CLAUDE_BIN_KEY *= 'claude_bin'*

The top-level config key naming the command that starts a session. See
[`crowsnest.account.claude_bin()`](crowsnest.account.html.md#crowsnest.account.claude_bin) for what a person would put there and why.

### crowsnest.config.CONFIG_ENV_VAR *= 'CROWSNEST_CONFIG'*

Overrides the config file location outright.

### crowsnest.config.DFLT_FRESH_SECONDS *= 3600.0*

How recently a remote home’s registry record must have changed to count as live.

### crowsnest.config.GUARD_KEY *= 'guard'*

The config table bounding how many sessions a machine runs, and how it sheds them (#171).

### *class* crowsnest.config.GuardSettings(protect=frozenset({}), max_sessions=None, min_available_mb=1536, session_mb=330, reserve_mb=2048, idle_hours=24.0, archive_quiet_minutes=15.0, require_done=True, reap='report', max_closes=3, notify='', drop_zones=(), pressure_below_percent=0.0, pressure_every_hours=6.0, recent_days=0, resources=False, load_per_core_above=4.0, disk_free_below_percent=5.0, disk_free_below_gb=0.0, bin_above_gb=0.0, bin_stale_hours=24.0, swap_above_gb=0.0, alert_every_hours=6.0, propose_every_hours=24.0, propose_idle_days=3.0, bin_keep_days=7, scratch_roots=(), watch_queues=True, writers_window_hours=3.0, beacon='', beacon_to='', history=True, serves_apps=False, handler='', handover_after_minutes=30.0, bias_outside_gb=0.0, oom=<factory>)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The `[guard]` table, validated: the spawn gate, the reaper and the OOM tiers.

Sizes are in megabytes. `max_sessions` `None` derives the cap from the machine’s
memory ([`crowsnest.guard.session_cap()`](crowsnest.guard.html.md#crowsnest.guard.session_cap)); `reap` is what `crowsnest guard
tick` does with the sessions it would close: `"report"` (the default) only says.

```pycon
>>> GuardSettings().reap, GuardSettings().oom["idle"]
('report', 800)
>>> GuardSettings(reap='kill')
Traceback (most recent call last):
  ...
ValueError: reap must be one of off, report, apply, not 'kill'
```

### *class* crowsnest.config.Home(name, path, remote=False, fresh_seconds=3600.0, liveness='', account='', link_scheme='https')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One Claude Code config directory to read, and how to judge liveness in it.

#### account *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

The account’s name as the person says it (`iqc`), where it differs from the
home’s name; a claim on a private repository shows it ([`crowsnest.ghclaims`](crowsnest.ghclaims.html.md#module-crowsnest.ghclaims)).

#### link_scheme *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= 'https'*

a browser’s own
(`x-safari-https`) opens the link in the browser signed in to this account.

* **Type:**
  The scheme this home’s session links are printed with (#563)

#### liveness *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

`"fresh"` for a remote home, else `"pid"`.

* **Type:**
  `""` derives it

### crowsnest.config.PUBLISH_KEY *= 'publish'*

The config table saying where `crowsnest publish` sends the page.

### *class* crowsnest.config.PublishSettings(to='', command=(), console='', refs=False, actions=False, owed=False, blocked=False, questions=False, owed_check=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The `[publish]` table, validated: where the page goes ([`crowsnest.publish`](crowsnest.publish.html.md#module-crowsnest.publish)).

At most one of `to` and `command`. Neither is fine until something publishes.

```pycon
>>> PublishSettings().to, PublishSettings().command
('', ())
```

#### owed_check *: [bool](https://docs.python.org/3/builtins/functions.html#bool)* *= False*

needs `owed` and a console.

* **Type:**
  A Check button on each Owed row (#512)

### crowsnest.config.REPORT_KEY *= 'report'*

The config table saying how the report’s rows are built.

### *class* crowsnest.config.ReportSettings(ledger_dir=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The `[report]` table, validated: how the report builds its rows, which the attention
verbs and the watcher must build the same way ([`crowsnest.rows.RowContext`](crowsnest.rows.html.md#crowsnest.rows.RowContext)).

```pycon
>>> ReportSettings().ledger_dir is None
True
```

### crowsnest.config.SPAWN_PERMISSION_MODE_KEY *= 'spawn_permission_mode'*

The top-level config key naming the permission mode a spawned session starts in. See
`crowsnest.spawn.pick_permission_mode()` for the order the choices are taken in.

### crowsnest.config.WATCH_KEY *= 'watch'*

The config table holding `crowsnest watch`’s selection (#141).

### *class* crowsnest.config.WatchSettings(kinds=None, mute=frozenset({}), drop=(), keep=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The `[watch]` table, validated: which kinds `crowsnest watch` prints
(`None`: all) and which sessions it never mentions.

```pycon
>>> WatchSettings().kinds is None
True
```

#### drop *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

Patterns (`re`) a printed line must not match, and of which it must match one
when any is given (#627): what a lookout’s `grep -E -f` did.

### crowsnest.config.attention_settings(`*`, path=None)

The config file’s `[attention]` table, or the defaults when it has none.

Refuses a key it does not know rather than ignoring it: a misspelt `evening_hours`
that silently kept 18:00 would be found only by someone wondering why their evening
starts at six.

* **Return type:**
  [`AttentionSettings`](#crowsnest.config.AttentionSettings)

### crowsnest.config.claude_bin_setting(`*`, path=None)

The `claude_bin` the config file names, or `''` when it names none.

```toml
claude_bin = "claude-next"   # a name on PATH, or an absolute path
```

Whether it can actually run is [`crowsnest.account.claude_bin()`](crowsnest.account.html.md#crowsnest.account.claude_bin)’s business, not
this module’s: reading a config file and vetting a command are different jobs, and
the one that fails needs to say so in terms of the command.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.config.config_path(path=None)

`path`, else `$CROWSNEST_CONFIG`, else `$XDG_CONFIG_HOME/crowsnest/config.toml`.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.config.configured_homes(`*`, path=None)

The homes the config file’s `[[homes]]` entries name; `[]` when it names none.

[`homes()`](#crowsnest.config.homes) falls back to the default home, whose path is whatever
`$CLAUDE_CONFIG_DIR` the *running* process has. That is right for reading, and
wrong for anything that must mean the same home in another account’s terminal: a
command printed for later pasting ([`crowsnest.lineage.open_command()`](crowsnest.lineage.html.md#crowsnest.lineage.open_command)), say.

```pycon
>>> configured_homes(path='/nonexistent-config-for-doctest')
[]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Home`](#crowsnest.config.Home)]

### crowsnest.config.guard_settings(`*`, path=None)

The config file’s `[guard]` table, or the defaults when it has none.

```toml
[guard]
protect = ["cn-tw"]        # never gated, never reaped, OOM tier "protected"
max_sessions = 12          # default: derived from MemTotal, reserve and session_mb
min_available = "1.5G"     # refuse a spawn that would leave less MemAvailable
session_mb = 330           # what one more session is expected to take
reserve = "2G"             # memory kept for everything that is not a session
idle_hours = 24            # the reaper's idle threshold
archive_quiet_minutes = 15 # a session that said it can be archived, quiet this long
require_done = true        # the reaper closes only a session whose ledger says done
                           # and whose last message asks nothing; false drops both
reap = "report"            # what `crowsnest guard tick` does: off, report, apply
max_closes = 3             # at most this many closes per run
notify = "https://ntfy.sh/<topic>"   # where closes and new lookout links are pushed
drop_zones = ["~/deploys/site"]  # checkouts a deploy rewrites: their dirt is never a session's work (#321)
pressure_below_percent = 10  # tick proposes closing finished sessions below this; 0 (default) = off (#216)
pressure_every_hours = 6     # at most one such proposal this often
recent_days = 30           # record each closed session for a finder; 0 (default) = off (#514)
resources = true           # the resource check: load, memory, disk, the bin (#381); off by default
load_per_core_above = 4    # 5-minute load average per core that alerts (0 = never)
disk_free_below_percent = 5  # free space on the data volume that alerts (0 = never)
disk_free_below_gb = 0     # the same in gigabytes (0 = never)
bin_stale_hours = 24       # the job that clears the agents' bin has not finished well for this long (0 = never)
bin_above_gb = 0           # the bin size that alerts (0, the default = never: the job sees to it)
swap_above_gb = 8          # swap in use that alerts (0 = never); macOS counts compressed memory as available, swap does not lie
alert_every_hours = 6      # at most one push per figure this often, and only on a crossing
propose_every_hours = 24   # how often the close pass (git over every idle session) runs; 0 = never
propose_idle_days = 3      # a session idle this long whose ledger says nothing is proposed
bin_keep_days = 7          # the report says how much of the bin is older than this
scratch_roots = ["~/Library/Caches"]  # folders whose largest children a disk alert names
watch_queues = true        # alert when a lander or cadence on this machine stops ticking
writers_window_hours = 3   # the report's biggest writers and free-space change cover this long
beacon = "mac"             # record memory, swap and disk as beaconry notices of this source (needs resources)
beacon_to = "user@host:/srv/beaconry/history"  # copy them to the machine that reads them
history = true             # keep one line of figures per tick under data_dir()/guard/history/ (needs resources)
handler = "cn-mac"         # the session a sustained load crossing is handed to (#635; needs resources)
handover_after_minutes = 30  # how long the load stays over before the handover
bias_outside_gb = 8        # while memory or swap is crossed, a user's process outside Claude this big is killed first (#646; 0 = never)
serves_apps = true         # this machine serves apps: a new session needs --for-app or --owner-asked (default false)

[guard.oom]
protected = -300
busy = 300
waiting = 500
idle = 800
outside = 900              # an outside hog's bias, when bias_outside_gb is set: above every session
```

A key the table does not know is an error, as in `[attention]`.

* **Return type:**
  [`GuardSettings`](#crowsnest.config.GuardSettings)

### crowsnest.config.homes(`*`, path=None)

The configured homes, or the default one when the config file names none.

A config file that cannot be parsed is an error worth seeing, not a silent fallback:
a person who wrote one meant it.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Home`](#crowsnest.config.Home)]

### crowsnest.config.publish_settings(`*`, path=None)

The config file’s `[publish]` table, or the defaults when it has none.

```toml
[publish]
to = "me@myserver:/srv/crowsnest/index.html"   # or a local path
# command = ["aws", "s3", "cp", "{page}", "s3://my-bucket/crowsnest.html"]
# console = "/api/crowsnest"   # the page's own store: an interactive page
# refs = true                  # ask GitHub (gh) what the references are now
# actions = true               # write a generated action line per Needs-you item
# owed = true                  # an Owed register: openloops' manual-task issues
# blocked = true               # a Free to proceed register: issues whose blockers closed
# owed_check = true            # a Check button per Owed row (held ask; needs owed, console)
```

A key the table does not know is an error, as in `[attention]`, and so is giving
both: which one wins would be a guess.

* **Return type:**
  [`PublishSettings`](#crowsnest.config.PublishSettings)

### crowsnest.config.report_settings(`*`, path=None)

The config file’s `[report]` table, or the defaults when it has none.

```toml
[report]
ledger_dir = "~/sync/crowsnest/ledger"   # the ledgers rows are triaged from
```

`ledger_dir` must be absolute or start with `~`. A relative one would name a
different directory for each command run from a different place – the report from one,
`crowsnest watch` from another – which is the disagreement this setting exists to
end. A key the table does not know is an error, as in `[attention]`.

* **Return type:**
  [`ReportSettings`](#crowsnest.config.ReportSettings)

### crowsnest.config.root_bypass_ok_setting(`*`, path=None)

Whether the config file says the bypass flag works as root here (default `False`).

```toml
claude_bin = "/usr/local/bin/claude-launcher"   # sets IS_SANDBOX=1 for root
root_bypass_ok = true
```

Claude Code refuses `--dangerously-skip-permissions` to root unless its own
environment has `IS_SANDBOX=1`. When this process’s environment has it, crowsnest
sees that for itself; a launcher that sets it only for the child is invisible from
here, and this key is how a person says so (#161).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.config.spawn_memory_max_setting(`*`, path=None)

The `spawn_memory_max` the config file names, or `None` when it names none.

```toml
spawn_memory_max = "8G"   # each session and all it starts; "" = no limit
```

The hard memory limit of a session started here that is given none
(`crowsnest.spawn.pick_memory_max()`). It needs Linux’s systemd.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.config.spawn_model_setting(`*`, path=None)

The `spawn_model` the config file names, or `None` when it names none.

```toml
spawn_model = "sonnet"   # or "haiku", "opus", ... ; "" = the account's default
```

The model a spawn starts on when it names none (`crowsnest.spawn.pick_model()`).
`""` restores the old behaviour: no `--model`, so the session inherits whatever
the account’s settings say, which is the expensive model exactly when nobody chose.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.config.spawn_permission_mode_setting(`*`, path=None)

The `spawn_permission_mode` the config file names, or `None` when it names none.

```toml
spawn_permission_mode = "acceptEdits"   # or "bypass", "plan", ... ; "" = claude's own
```

It is the mode for spawns from *outside* any session – a watchdog’s cron job, a
shell; a session spawning another passes on its own mode instead
(`crowsnest.spawn.pick_permission_mode()`). `None` when the file names none.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.config.watch_settings(`*`, path=None)

The config file’s `[watch]` table, or the defaults (everything) when it has none.

```toml
[watch]
kinds = "loud"            # or a list: ["waiting", "error", "stopped"]; "all"
mute = ["noisy-sweep"]    # session names, or name@home
drop = ["\*\*idle\*\*"]   # patterns a printed line must not match
keep = []                 # patterns it must match one of (empty: any)
```

`kinds` takes the names [`crowsnest.watch.kinds_of()`](crowsnest.watch.html.md#crowsnest.watch.kinds_of) knows; an unknown one, or
a key the table does not know, is an error, as in `[attention]`.

* **Return type:**
  [`WatchSettings`](#crowsnest.config.WatchSettings)
