# crowsnest.login

Is Claude Code logged in, as a session started from here would be? (#718)

A keeper that restarts a session on an account that is not logged in starts nothing, over
and over. Reading `~/.claude/.credentials.json` to find out is wrong as soon as the
account is a long-lived token in the environment: the file goes stale and the answer is
*no* while every session works. So this asks Claude Code itself (`claude auth status`),
with the binary and in the environment a spawned session gets.

That environment is the spawner’s, not this process’s: a running tmux server gives a new
session *its* variables, so they are read from the server ([`session_env()`](#crowsnest.login.session_env)); a
terminal tab starts from the person’s shell, which cannot be read from here. On macOS the
login is in the keychain, which a scheduler’s process may not reach though the session
would, so a *no* there is taken as unknown.

[`login_status()`](#crowsnest.login.login_status) never raises, and answers *no* only when Claude Code says so where
the environment is known: an answer it cannot read is `ok: None`, and the caller goes on
as if it had not asked.

### Module Attributes

| [`TOKEN_ONLY`](#crowsnest.login.TOKEN_ONLY)   | What a login by a long-lived token cannot do.   |
|---------------------------------------------------------------|-------------------------------------------------|

### Functions

| [`login_status`](#crowsnest.login.login_status)(\*[, home, config, env_of, run])   | `{"ok", "method", "why"}`: whether a session started now would be logged in.                                                                         |
|--------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`session_env`](#crowsnest.login.session_env)(\*[, home, run])                    | The environment a session spawned now under account `home` would get, and whether that is known (`False`: a terminal tab, whose shell sets its own). |

### crowsnest.login.TOKEN_ONLY *= 'logged in with a long-lived token: sessions run, but Remote Control needs a full claude.ai login (\`claude auth login\`), so the Claude app cannot reach this one'*

What a login by a long-lived token cannot do.

### crowsnest.login.login_status(\*, home=None, config=None, env_of=<function session_env>, run=<function run>)

`{"ok", "method", "why"}`: whether a session started now would be logged in.

`ok` is `True`, `False` (Claude Code says it is not) or `None` (it cannot be
told). `method` is Claude Code’s word for how (`claude.ai`, `oauth_token`).
`why` is a sentence when there is something to say: how to log in, or
[`TOKEN_ONLY`](#crowsnest.login.TOKEN_ONLY). `env_of` and `run` are the seams a test replaces.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.login.session_env(\*, home=None, run=<function run>)

The environment a session spawned now under account `home` would get, and whether
that is known (`False`: a terminal tab, whose shell sets its own).

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`bool`](https://docs.python.org/3/builtins/functions.html#bool)]
