# crowsnest.plaincommand

Refuse a shell command that would stop on a question nobody is there to answer.

Claude Code reads a Bash command before it runs it. One it cannot follow the way the shell
will, it holds and asks a person about, in any permission mode when a removal may be in it.
A session that works alone then waits until somebody looks. This `PreToolUse` hook (kind
[`KIND`](#crowsnest.plaincommand.KIND)) says no at once instead, to the session: it writes the steps to a script and
goes on. The person is asked nothing more than before.

What is refused ([`RULES`](#crowsnest.plaincommand.RULES)), each by its name:

`zsh`
: an expansion only zsh knows: `${(f)x}`, a glob with a qualifier, `*(N)`.

`sed`
: `sed -i` whose script escapes something (`\"`, `\.`, `\/`), in a command that
  does more than that.

`heredoc`
: a heredoc with more commands after it, in a command that also removes a file or edits
  one in place.

`rm`
: `rm` on a variable that may be empty. One the command itself gives a value, or guards
  (`${dir:?}`), is not.

`any-heredoc`
: every heredoc with more commands after it. Allowed unless the config says otherwise:
  most of them run without a question, and many sessions write that way all day.

Text in quotes and in a heredoc’s body is no command, so a script or a message that holds
one of these passes. The refusal leaves room for a wrong yes: it costs the session one more
step, where a missed one can cost hours.

It is nobody’s by default, since it also reads what a person’s own session runs.
`[plain_commands] sessions` in the config file turns it on: `"spawned"` for the sessions
crowsnest started, `"all"` for every one. No payload says whether somebody is there (a
person may use any permission mode, and may open a session crowsnest started), so
“spawned” is the nearest thing to it that is recorded: the ids of the sessions crowsnest
started or resumed. One whose id changed since (`/clear`) is refused nothing. `allow` names the rules to leave out
([`DFLT_ALLOWED`](#crowsnest.plaincommand.DFLT_ALLOWED)); `allow = []` leaves none out.

The hook runs before every Bash command, so [`PREFILTER`](#crowsnest.plaincommand.PREFILTER) keeps Python out of those
that hold none of the marks. A failure lets the command through.

### Module Attributes

| [`KIND`](#crowsnest.plaincommand.KIND)         | The hook kind this module answers (`crowsnest hook plain-command`).                                                               |
|---------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------|
| [`PREFILTER`](#crowsnest.plaincommand.PREFILTER)    | POSIX shell that starts crowsnest only for a command that holds a mark of [`RULES`](#crowsnest.plaincommand.RULES). |
| [`RULES`](#crowsnest.plaincommand.RULES)        | its name, what finds it, and what the refusal calls it.                                                                           |
| [`DFLT_ALLOWED`](#crowsnest.plaincommand.DFLT_ALLOWED) | The rules left out where the config file says nothing.                                                                            |

### Functions

| [`handle`](#crowsnest.plaincommand.handle)(payload, \*[, settings, spawned])   | The refusal of the Bash call `payload` describes, or `""` where it may run.   |
|---------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------|
| [`refused`](#crowsnest.plaincommand.refused)(command, \*[, allow])              | The names of the rules `command` breaks.                                      |
| [`why_not_plain`](#crowsnest.plaincommand.why_not_plain)(names)                       | What the session reads.                                                       |

### crowsnest.plaincommand.DFLT_ALLOWED *= ('any-heredoc',)*

The rules left out where the config file says nothing.

### crowsnest.plaincommand.KIND *= 'plain-command'*

The hook kind this module answers (`crowsnest hook plain-command`).

### crowsnest.plaincommand.PREFILTER *= 'in=$(cat); m=; case "$in" in \*\\'<<\\'\*|\*\\'${\\'[\\\\(=~^]\*|\*\\'\*(\\'\*|\*\\'?(\\'\*|\*\\'](\\'\*) m=1;; \*[!a-mo-su-zA-Z0-9_]sed[!a-zA-Z0-9_]\*) case "$in" in \*-i\*|\*-[a-zA-Z]i\*|\*-[a-zA-Z][a-zA-Z]i\*|\*--in-place\*) m=1;; esac;; esac; case "$in" in \*[!a-mo-su-zA-Z0-9_]rm[!a-zA-Z0-9_]\*) case "$in" in \*\\'$\\'\*) m=1;; esac;; esac; [ -z "$m" ] || printf \\'%s\\' "$in" | crowsnest hook plain-command'*

POSIX shell that starts crowsnest only for a command that holds
a mark of [`RULES`](#crowsnest.plaincommand.RULES). The payload is JSON: `<` and `$` are as typed, and a line
break or a tab before a name is `\\n` or `\\t`. One mark at a time: a pattern of
several takes dash seconds on a long command.

* **Type:**
  The registered command

### crowsnest.plaincommand.RULES *= {'any-heredoc': (<function \_heredoc>, 'a heredoc with more commands after it'), 'heredoc': (<function <lambda>>, 'a heredoc with more commands after it, and a removal or an edit in place'), 'rm': (<function \_rm>, '\`rm\` on a variable that may be empty (guard it: \`${dir:?}\`)'), 'sed': (<function \_sed>, '\`sed -i\` with escapes among other commands'), 'zsh': (<function \_zsh>, 'an expansion only zsh knows')}*

its name, what finds it, and what the refusal calls it.

* **Type:**
  Each rule

### crowsnest.plaincommand.handle(payload, \*, settings=None, spawned=<function spawned_sessions>)

The refusal of the Bash call `payload` describes, or `""` where it may run.

```pycon
>>> call = {"tool_name": "Bash", "tool_input": {"command": 'rm "$X"'}, "session_id": "s"}
>>> handle(call, settings=PlainCommandSettings())
''
>>> on = PlainCommandSettings(sessions="spawned")
>>> handle(call, settings=on, spawned=lambda: {"t"})
''
>>> handle(call, settings=on, spawned=lambda: {"s"})[:9]
'Not run: '
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.plaincommand.refused(command, `*`, allow=('any-heredoc',))

The names of the rules `command` breaks.

```pycon
>>> refused("git status && ls -la | head"), refused('rm -rf "$OUT"')
([], ['rm'])
>>> refused('rm -rf "$OUT"', allow=['rm'])
[]
>>> note = "cat > n.md <<'E'\nhello\nE\ngit add n.md"
>>> refused(note), refused(note + " && rm old.md"), refused(note, allow=[])
([], ['heredoc'], ['any-heredoc'])
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.plaincommand.why_not_plain(names)

What the session reads.

```pycon
>>> print(why_not_plain(['heredoc']))
Not run: a heredoc with more commands after it, and a removal or an edit in place. Claude Code may hold such a command for a person, and nobody may be there. Write the steps to a script in your scratchpad (the Write tool), then run `bash that-script.sh`.
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
