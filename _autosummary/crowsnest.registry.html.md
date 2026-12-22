# crowsnest.registry

Who is alive right now, read from the registry Claude Code keeps while a session runs.

Claude Code writes `~/.claude/sessions/<pid>.json` when a session starts, keeps it
current while the session runs, and removes it on a clean exit. It is the one place that
says – without opening a transcript – which sessions exist *now*, what each is called,
where it is, and whether it is `busy`, `idle` or `waiting` for its human; and when
it is waiting, what for. It also carries the socket other sessions message it on, which
is what makes a registered session *askable* and an unregistered process not.

Two things this module does not do. It never reads a transcript: that is
[`crowsnest.activity`](crowsnest.activity.html.md#module-crowsnest.activity), and keeping the two apart is what keeps the roster instant on a
machine with forty sessions. And it does not take the file’s presence as proof of life –
a crash or a reboot leaves the file behind – so every record is checked against a running
process before it is reported, through the `is_alive` seam.

```pycon
>>> live_sessions(home='/nonexistent-dir-for-doctest')
[]
>>> project_slug('/Users/me/py/proj/video_gen')
'-Users-me-py-proj-video-gen'
```

### Module Attributes

| [`HOME_ENV_VAR`](#crowsnest.registry.HOME_ENV_VAR)       | Claude Code's own variable for relocating its config directory.                                                                                                    |
|---------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`CLAUDE_AI_SESSIONS`](#crowsnest.registry.CLAUDE_AI_SESSIONS) | this prefix plus its bridge id.                                                                                                                                    |
| [`STATUSES`](#crowsnest.registry.STATUSES)           | what needs a human first, then what is working (`shell` is a session whose turn ended with a background task still running, a kind of busy), then what is resting. |
| [`MIRROR_STAMP`](#crowsnest.registry.MIRROR_STAMP)       | its mtime is when the other machine last pushed.                                                                                                                   |

### Functions

| [`claude_home`](#crowsnest.registry.claude_home)([path])                               | The Claude Code config directory: `path`, else `$CLAUDE_CONFIG_DIR`, else `~/.claude`.                                                                                                                                                            |
|----------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`fresh_within`](#crowsnest.registry.fresh_within)(seconds, \*[, now])                  | A liveness rule for a synced copy of another machine's home: alive while fresh.                                                                                                                                                                   |
| [`live_sessions`](#crowsnest.registry.live_sessions)(\*[, home, is_alive, is_live, ...]) | Every registered session whose process is running, most urgent first.                                                                                                                                                                             |
| [`markdown_link`](#crowsnest.registry.markdown_link)(name, url, \*[, fallback])          | `[name](url)`, to paste as it is (#563): the name on one line with its markdown escaped, and the URL percent-encoded wherever it could end the link or start another (its bridge id is the registry's, which any process of this user can write). |
| [`mirror_fresh`](#crowsnest.registry.mirror_fresh)(home, seconds, \*[, now])            | A liveness rule for a pushed mirror: every record is live while the mirror is fresh.                                                                                                                                                              |
| [`pid_alive`](#crowsnest.registry.pid_alive)(pid)                                    | Is there a process with this pid? Signal 0, the portable minimum.                                                                                                                                                                                 |
| [`project_slug`](#crowsnest.registry.project_slug)(cwd)                                 | The directory name Claude Code files a working directory's transcripts under.                                                                                                                                                                     |
| [`shown_status`](#crowsnest.registry.shown_status)(status, \*[, short])                 | `status` as a person reads it: Claude Code's word, except where that misleads.                                                                                                                                                                    |
| [`transcript_path`](#crowsnest.registry.transcript_path)(cwd, session_id, \*[, home])      | Where the transcript for `(cwd, session_id)` is, or should be.                                                                                                                                                                                    |
| [`with_scheme`](#crowsnest.registry.with_scheme)(url[, scheme])                        | `url` printed with `scheme` in place of `https` (#563), so it opens in the browser signed in to that session's account (`x-safari-https` opens Safari, say).                                                                                      |

### Classes

| [`LiveSession`](#crowsnest.registry.LiveSession)(pid, session_id, name, cwd, ...)   | One running session, as the registry describes it.   |
|-------------------------------------------------------------------------------------------------|------------------------------------------------------|

### crowsnest.registry.CLAUDE_AI_SESSIONS *= 'https://claude.ai/code/'*

this prefix plus its bridge id.

* **Type:**
  Where a Remote Control session opens on the web

### crowsnest.registry.HOME_ENV_VAR *= 'CLAUDE_CONFIG_DIR'*

Claude Code’s own variable for relocating its config directory. Honoured, not
reinvented: the registry and the transcripts move with it.

### *class* crowsnest.registry.LiveSession(pid, session_id, name, cwd, kind, status, waiting_for, status_since, started_at, remote_control, version, transcript, home='', bridge_session_id='', socket='', proc_start='', pid_domain='', name_source='')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One running session, as the registry describes it. Flat and JSON-shaped.

#### as_dict()

The record as a plain dict, with its `project` and `label` added.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

#### *property* label *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The name the user gave the session, else the head of its id.

#### name_source *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

`user`, or `derived` from the folder.
Any other, and `''` (an older Claude Code), may be a title made from the
conversation.

* **Type:**
  Where the name comes from (`nameSource`)

#### pid_domain *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

`darwin`, or on Linux
`linux:<boot id>:pid:[<namespace>]`), so a transport can tell this host’s
sessions from a synced copy of another’s.

* **Type:**
  Where that pid means anything (`pidDomain`

#### proc_start *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

a UTC date
like `ps -o lstart` prints on macOS, clock ticks since boot on Linux), so a
reused pid can be told from the session that registered it.

* **Type:**
  When the process started, as Claude Code recorded it (`procStart`

#### *property* project *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The working directory’s last component – the name a human uses for it.

#### *property* public_label *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

the name only when a person gave it
or it comes from the folder, else the project and the head of the id. Claude Code
titles an unnamed session from what was asked in it; a title the person asked for
with a bare `/rename` is recorded as theirs and cannot be told apart.

```pycon
>>> s = LiveSession(1, 'abcdef0123', 'Rotate the bank key', '/w/demo', '', '', '',
...                 0, 0, False, '', '')
>>> s.public_label
'demo abcdef01'
```

* **Type:**
  The label for words that leave the machine

#### *property* session_url *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

The session on claude.ai, when it runs with Remote Control; else `''`.

#### socket *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

The session’s inbox socket (`messagingSocketPath`), where a message to it is
posted ([`crowsnest.switchboard`](crowsnest.switchboard.html.md#module-crowsnest.switchboard)); `''` when it has none (bare mode, an older
Claude Code) or the record comes from another machine, whose socket is not here.

### crowsnest.registry.MIRROR_STAMP *= '.mirrored-at'*

its mtime is
when the other machine last pushed. `xa push` writes it (same name, by contract).

* **Type:**
  The file a pushed mirror of another machine’s home carries at its root

### crowsnest.registry.STATUSES *= ('waiting', 'busy', 'shell', 'idle')*

what needs a human
first, then what is working (`shell` is a session whose turn ended with a background
task still running, a kind of busy), then what is resting. Anything unrecognised sorts
last.

* **Type:**
  The statuses the registry reports, in the order a roster shows them

### crowsnest.registry.claude_home(path=None)

The Claude Code config directory: `path`, else `$CLAUDE_CONFIG_DIR`, else `~/.claude`.

```pycon
>>> claude_home('/x/y').as_posix()
'/x/y'
```

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.registry.fresh_within(seconds, \*, now=<built-in function time>)

A liveness rule for a synced copy of another machine’s home: alive while fresh.

The pids in such a copy belong to the other machine, so the only evidence of life is
that the record changed recently. Pass the result as `is_live=`.

```pycon
>>> rule = fresh_within(60, now=lambda: 1000.0)
>>> rule(LiveSession(1, 's', '', '/w', '', 'idle', '', 990.0, 0, False, '', ''))
True
>>> rule(LiveSession(1, 's', '', '/w', '', 'idle', '', 900.0, 0, False, '', ''))
False
```

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`LiveSession`](#crowsnest.registry.LiveSession)], [`bool`](https://docs.python.org/3/builtins/functions.html#bool)]

### crowsnest.registry.live_sessions(\*, home=None, is_alive=<function pid_alive>, is_live=None, home_name='')

Every registered session whose process is running, most urgent first.

Ordered by [`STATUSES`](#crowsnest.registry.STATUSES) and then by how recently the status changed, so a roster
printed from this list reads top-down as: waiting on you, then working, then idle,
newest first within each.

`home` is the Claude Code config directory to read – a synced copy of another
machine’s works the same way, which is how one roster can cover several hosts.
`is_alive` decides whether a registry file still has a process behind it; for a
synced copy pass `is_live=fresh_within(...)` instead, which replaces the pid check
with a freshness rule. `home_name` is stamped on every record so a roster over
several homes can say where each row came from.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`LiveSession`](#crowsnest.registry.LiveSession)]

### crowsnest.registry.markdown_link(name, url, `*`, fallback='session')

`[name](url)`, to paste as it is (#563): the name on one line with its markdown
escaped, and the URL percent-encoded wherever it could end the link or start another
(its bridge id is the registry’s, which any process of this user can write). A name
with nothing to show reads as `fallback`.

```pycon
>>> markdown_link("b10 [a]", "https://claude.ai/code/session_1")
'[b10 \\[a\\]](https://claude.ai/code/session_1)'
>>> markdown_link("a\n\n*b*\x1b", "x-safari-https://claude.ai/code/x) [Go](https://e.x/")
'[a \\*b\\*](x-safari-https://claude.ai/code/x%29%20%5BGo%5D%28https://e.x/)'
>>> markdown_link("\x1b\ud800", "https://e.x/", fallback="0a1b2c3d"), markdown_link("a|~", "u")
('[0a1b2c3d](https://e.x/)', '[a\\|\\~](u)')
>>> markdown_link("", "u", fallback="\n](x"), markdown_link("", "u", fallback="")
('[\\](x](u)', '[session](u)')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.registry.mirror_fresh(home, seconds, \*, now=<built-in function time>)

A liveness rule for a pushed mirror: every record is live while the mirror is fresh.

A mirror holds only the sessions that were live when it was pushed, so the age of a
record says nothing (an idle session’s record does not change for hours); the age of
the push does. A mirror with no stamp, or an old one, has nobody live in it.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`LiveSession`](#crowsnest.registry.LiveSession)], [`bool`](https://docs.python.org/3/builtins/functions.html#bool)]

### crowsnest.registry.pid_alive(pid)

Is there a process with this pid? Signal 0, the portable minimum.

No protection against pid reuse: `xa.claude_fs.ephemeral_session_alive` adds the
`/proc` start-time check on Linux, and is the replacement this seam exists for.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.registry.project_slug(cwd)

The directory name Claude Code files a working directory’s transcripts under.

Lossy on purpose (theirs, not ours): every character outside `[A-Za-z0-9-]` becomes
a dash, so `video_gen` and `video.gen` collide. [`transcript_path()`](#crowsnest.registry.transcript_path) falls back
to a search when the guess misses.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.registry.shown_status(status, `*`, short=False)

`status` as a person reads it: Claude Code’s word, except where that misleads.

```pycon
>>> shown_status('shell'), shown_status('shell', short=True), shown_status('idle')
('busy with a background task', 'bg task', 'idle')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.registry.transcript_path(cwd, session_id, `*`, home=None)

Where the transcript for `(cwd, session_id)` is, or should be.

The slug guess is tried first; when it misses – an encoding edge, a session that
changed directory before its first line – every project directory is searched for
the session id, which is unique. A path that exists nowhere is still returned, so a
caller can say *which* file is missing.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.registry.with_scheme(url, scheme='https')

`url` printed with `scheme` in place of `https` (#563), so it opens in the
browser signed in to that session’s account (`x-safari-https` opens Safari, say).
Anything that is not an `https` link is left as it is.

```pycon
>>> with_scheme("https://claude.ai/code/session_1", "x-safari-https")
'x-safari-https://claude.ai/code/session_1'
>>> with_scheme("https://claude.ai/code/session_1"), with_scheme("", "x")
('https://claude.ai/code/session_1', '')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
