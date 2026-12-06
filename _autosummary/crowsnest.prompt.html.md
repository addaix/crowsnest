# crowsnest.prompt

What a session has typed and not sent: read off its tmux pane (#377).

Closing a session throws away whatever sits in its prompt box, and nothing else holds it:
the transcript records a prompt only once it is sent. So the reaper keeps a session whose
box holds text (`crowsnest.guard.check_prompt_empty()`).

The box
: Claude Code draws it between two rule lines of `─` at the bottom of the screen, its
  first line opening with `❯`. An empty box often shows a *suggestion* there, drawn
  dim (SGR 2), which a plain `tmux capture-pane -p` cannot tell from typed text.
  [`unsent_text()`](#crowsnest.prompt.unsent_text) reads the pane *with* its escapes (`-e`) and keeps only text
  that is not dim. Only the bottom pair of rules is read: a box that is not a `❯`
  prompt there (a dialog, bash or memory mode) is “cannot tell”, never an older box
  further up.

The pane
: [`dflt_peek()`](#crowsnest.prompt.dflt_peek) finds the session’s pane by its terminal: the pane whose tty is the
  `claude` process’s, so a session started through a wrapper or a nested shell is
  found as well. The panes are listed once per run. A session whose terminal is no
  tmux pane (an iTerm tab, a plain terminal) has nothing to read, and it says so with
  `None`; a session that is not in the foreground of its pane (suspended behind
  another program) cannot be read, and that raises.

Failures keep
: Only “tmux is not installed” and “no tmux server is running” mean there are no panes.
  Any other failure to list or capture raises [`OSError`](https://docs.python.org/3/builtins/exceptions.html#OSError), which the reaper reads
  as “could not tell” and keeps the session. `tmux` is found on `PATH` or in the
  usual install places, since a scheduler’s `PATH` often lacks Homebrew’s.

Seam: the `peek=` field of [`crowsnest.guard.ReapContext`](crowsnest.guard.html.md#crowsnest.guard.ReapContext), `(session) -> str |
None`, reachable through the `ctx=` of `plan`, `reap`, `close` and `finished`;
`xa`’s pane reader is its replacement on another host.

### Module Attributes

| [`PROMPT_MARK`](#crowsnest.prompt.PROMPT_MARK)    | The first character of the prompt box's first line.                      |
|-----------------------------------------------------------------|--------------------------------------------------------------------------|
| [`TMUX_TIMEOUT_S`](#crowsnest.prompt.TMUX_TIMEOUT_S) | Seconds a tmux or ps call may take.                                      |
| [`TMUX_PLACES`](#crowsnest.prompt.TMUX_PLACES)    | Where tmux is installed when `PATH` does not say (a scheduler's `PATH`). |

### Functions

| [`dflt_peek`](#crowsnest.prompt.dflt_peek)(session, \*[, memo, tmux, terminal])   | The session's pane, captured with its escapes; `None` when its terminal is not a tmux pane (or it is another machine's).                                                                                            |
|---------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`dflt_tmux`](#crowsnest.prompt.dflt_tmux)(\*args)                                | `tmux args` on stdout; `None` when there is no tmux or no server.                                                                                                                                                   |
| [`panes`](#crowsnest.prompt.panes)(\*[, tmux])                                | Every tmux pane on this machine, by its tty's name (`ttys012`, `pts/3`): `(pane id, pane process id)`.                                                                                                              |
| [`terminal_of`](#crowsnest.prompt.terminal_of)(pid)                                 | `(tty, process group, the tty's foreground group)` of `pid`, or `None` when it has no terminal.                                                                                                                     |
| [`tmux_binary`](#crowsnest.prompt.tmux_binary)()                                    | Where tmux is: on `PATH`, else in [`TMUX_PLACES`](#crowsnest.prompt.TMUX_PLACES); `None` when nowhere.                                                                                                |
| [`unsent_text`](#crowsnest.prompt.unsent_text)(pane)                                | The text typed in the prompt box at the bottom of `pane` (captured with escapes); `""` when it is empty or shows only a dim suggestion; `None` when the bottom pair of rules holds no `❯` prompt, or there is none. |

### crowsnest.prompt.PROMPT_MARK *= '❯'*

The first character of the prompt box’s first line.

### crowsnest.prompt.TMUX_PLACES *= ('/opt/homebrew/bin/tmux', '/usr/local/bin/tmux', '/usr/bin/tmux')*

Where tmux is installed when `PATH` does not say (a scheduler’s `PATH`).

### crowsnest.prompt.TMUX_TIMEOUT_S *= 5.0*

Seconds a tmux or ps call may take.

### crowsnest.prompt.dflt_peek(session, \*, memo=None, tmux=<function dflt_tmux>, terminal=<function terminal_of>)

The session’s pane, captured with its escapes; `None` when its terminal is not
a tmux pane (or it is another machine’s). Raises [`OSError`](https://docs.python.org/3/builtins/exceptions.html#OSError) when the pane is
there but cannot be read, or the session is not in its foreground.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.prompt.dflt_tmux(\*args)

`tmux args` on stdout; `None` when there is no tmux or no server. Raises
[`OSError`](https://docs.python.org/3/builtins/exceptions.html#OSError) for any other failure, so the caller keeps rather than guesses.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.prompt.panes(\*, tmux=<function dflt_tmux>)

Every tmux pane on this machine, by its tty’s name (`ttys012`, `pts/3`):
`(pane id, pane process id)`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`int`](https://docs.python.org/3/builtins/functions.html#int)]]

### crowsnest.prompt.terminal_of(pid)

`(tty, process group, the tty's foreground group)` of `pid`, or `None` when
it has no terminal. Raises [`OSError`](https://docs.python.org/3/builtins/exceptions.html#OSError) when `ps` cannot say.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`int`](https://docs.python.org/3/builtins/functions.html#int), [`int`](https://docs.python.org/3/builtins/functions.html#int)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.prompt.tmux_binary()

Where tmux is: on `PATH`, else in [`TMUX_PLACES`](#crowsnest.prompt.TMUX_PLACES); `None` when nowhere.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.prompt.unsent_text(pane)

The text typed in the prompt box at the bottom of `pane` (captured with
escapes); `""` when it is empty or shows only a dim suggestion; `None` when the
bottom pair of rules holds no `❯` prompt, or there is none.

```pycon
>>> rule = '\x1b[38;5;244m' + '─' * 20 + '\x1b[39m'
>>> unsent_text('\n'.join([rule, '❯\xa0\x1b[2mTry "fix"\x1b[0m', rule, 'footer']))
''
>>> unsent_text('\n'.join([rule, '❯ please land', '  it now', rule]))
'please land\nit now'
>>> unsent_text('no box here') is None
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)
