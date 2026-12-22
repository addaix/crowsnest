# crowsnest.waitpush

One push when a session starts waiting for its person (#650).

A session that asks for a permission in a plain terminal, or in the background, waits
unseen. Claude Code says so through its `Notification` hook, about six seconds after
nobody answered, and `crowsnest hook notification` already runs there. With
`[wait_push] enabled = true` (off by default) that hook also pushes, to `[wait_push]
notify` or else `[guard] notify`: which session, what kind of answer it waits for, and
a link to it when it runs with Remote Control. Never the request itself, nor a title Claude
Code made from the conversation ([`crowsnest.registry.LiveSession.public_label`](crowsnest.registry.html.md#crowsnest.registry.LiveSession.public_label)): a
push goes through a relay.

**One push per wait.** A wait is the session’s id and the time its registry record began
to say `waiting`, so a second notification about the same prompt is quiet and the next
prompt is not. A session whose record does not say `waiting` has no such time; it is
pushed at most once per [`UNDATED_S`](#crowsnest.waitpush.UNDATED_S). The mark is an empty file dated by its push and
made before it, which only one of two hooks at once can make (of an undated wait, whose old
mark both may clear away, very rarely both). A push that fails takes it back and is not
retried: the hook’s log says so, and a further notification of the same wait pushes.

Where the `beacon` extra is installed, each push is a notice of beaconry’s source
[`SOURCE`](#crowsnest.waitpush.SOURCE): `beaconry list crowsnest-waits` shows them, and `beaconry silence crowsnest-waits
<session> --for 4h --reason ... --by ...` quiets one session (`'*'`: all). Without it,
or when beaconry fails, the push goes out all the same.

Answering from the push is not here: it needs an endpoint the phone can reach (#283).

```pycon
>>> asks('permission_prompt'), asks('idle_prompt')
('a permission', '')
```

### Module Attributes

| [`WAITS`](#crowsnest.waitpush.WAITS)     | The notification types that say a session waits for its person, and for what.   |
|------------------------------------------------------------|---------------------------------------------------------------------------------|
| [`SOURCE`](#crowsnest.waitpush.SOURCE)    | beaconry's source name for these notices.                                       |
| [`UNDATED_S`](#crowsnest.waitpush.UNDATED_S) | How long a push covers a session whose registry record does not date its wait.  |

### Functions

| [`asks`](#crowsnest.waitpush.asks)(notification_type)                         | What a session waits for, by its notification's type; `""` when it does not wait.                                                                                                                                       |
|--------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`check_key`](#crowsnest.waitpush.check_key)(label)                                | The session's name as beaconry silences it: one word.                                                                                                                                                                   |
| [`push_wait`](#crowsnest.waitpush.push_wait)(session, notification_type, \*, push) | Push once that `session` waits for its person; say what came of it: `pushed`, `failed` (a further notification would try again), `told` (this wait was already pushed), `silenced`, or `""` for a type that is no wait. |

### crowsnest.waitpush.SOURCE *= 'crowsnest-waits'*

beaconry’s source name for these notices.

### crowsnest.waitpush.UNDATED_S *= 1800.0*

How long a push covers a session whose registry record does not date its wait.

### crowsnest.waitpush.WAITS *= {'agent_needs_input': 'an answer', 'elicitation_dialog': 'an answer', 'elicitation_url_dialog': 'an answer', 'permission_prompt': 'a permission'}*

The notification types that say a session waits for its person, and for what.
`idle_prompt` is not one: a finished turn is not a question.

### crowsnest.waitpush.asks(notification_type)

What a session waits for, by its notification’s type; `""` when it does not wait.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.waitpush.check_key(label)

The session’s name as beaconry silences it: one word.

```pycon
>>> check_key('my session'), check_key('fixer')
('my-session', 'fixer')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.waitpush.push_wait(session, notification_type, `*`, push, folder=None, now=None)

Push once that `session` waits for its person; say what came of it: `pushed`,
`failed` (a further notification would try again), `told` (this wait was already
pushed), `silenced`, or `""` for a type that is no wait.

`push(title, body, link)` sends; `folder` keeps the marks (default
`data_dir()/waits`).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
