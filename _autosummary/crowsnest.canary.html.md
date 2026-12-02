# crowsnest.canary

The canary: one synthetic message, end to end, through the gate a connector uses.

A connector (claude.ai’s, through hatchway) queues a message for a session with
`crowsnest intent put` behind a confined gate, a courier delivers it, the session answers
with `crowsnest intent answer`, and the connector reads `crowsnest intent status`. Each
link has broken on its own at some point, and nothing said so until someone sent a real
message and waited. [`run_canary()`](#crowsnest.canary.run_canary) sends a message carrying a fresh word to a canary
session, through the same gate rule, and reads its status through that gate until the
session answers with the word, or a stage fails:

- `busy`: the sender’s hourly limit is used up (the owner’s own messages): the canary
  was refused, or waits in the queue behind that limit (#288) and will be delivered in
  turn; nothing was checked, and that is not a failure of the path;
- `send`: the gate refused the message, or could not be reached;
- `held`: the courier held it for a tap (a second gate the sender did not expect);
- `failed`: the courier refused it, or found no such session;
- `delivery`: still queued at the deadline (the courier is not running);
- `answer`: delivered, but no answer, or not the word, by the deadline (the session is
  busy, gone, or not reading).

The connector’s own front door (its OAuth and the client’s card) is outside the check: a
scheduled job cannot be a person in a chat. Everything from the gate inward is the
connector’s path.

```pycon
>>> got = run_canary('sink', send=lambda s, t: 'i1', status=lambda i: 'done: ' + WORD,
...                  word=WORD, sleep=lambda s: None)
>>> got['ok'], got['stage']
(True, 'done')
```

### Module Attributes

| [`STAGES`](#crowsnest.canary.STAGES)   | The stages a canary can stop at, in the order a message passes them.   |
|-----------------------------------------------------------|------------------------------------------------------------------------|

### Functions

| [`canary_text`](#crowsnest.canary.canary_text)(word)                                  | The message a canary sends: a plain request for one word, no work.                                                                                                                                                                                                     |
|-----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`gate_runner`](#crowsnest.canary.gate_runner)(\*[, host, agent, timeout, run])       | `(send, status)` for [`run_canary()`](#crowsnest.canary.run_canary) through `hatchway gate`: the rule a connector's `message_session` and `intent_status` use, on `host` over ssh (empty: here), as `agent` so the gate's log tells canary calls apart. |
| [`run_canary`](#crowsnest.canary.run_canary)(session, \*, send, status[, word, ...]) | Send one canary message to `session` and follow it to its answer.                                                                                                                                                                                                      |

### crowsnest.canary.STAGES *= ('busy', 'send', 'held', 'failed', 'delivery', 'answer', 'done')*

The stages a canary can stop at, in the order a message passes them.

### crowsnest.canary.canary_text(word)

The message a canary sends: a plain request for one word, no work.

```pycon
>>> canary_text('canary-1')
'Canary check of the message path: reply with the single word canary-1 and nothing else; no other work.'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.canary.gate_runner(\*, host='', profile, agent='canary', timeout=60.0, run=<function run>)

`(send, status)` for [`run_canary()`](#crowsnest.canary.run_canary) through `hatchway gate`: the rule a
connector’s `message_session` and `intent_status` use, on `host` over ssh (empty:
here), as `agent` so the gate’s log tells canary calls apart.

```pycon
>>> calls = []
>>> fake = lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0, 'i1\n', '')
>>> send, status = gate_runner(host='box', profile='p', run=fake)
>>> send('sink', 'say ok')
'i1'
>>> calls[0][0], calls[0][-2], calls[0][-1].startswith('hatchway gate --agent canary')
('ssh', 'box', True)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### crowsnest.canary.run_canary(session, \*, send, status, word=None, wait=300.0, every=15.0, sleep=<built-in function sleep>, clock=<built-in function monotonic>)

Send one canary message to `session` and follow it to its answer.

`send(session, text)` queues the message and returns the intent id;
`status(intent)` returns `intent status`’s line, `STATUS: ANSWER`. Returns
`{ok, stage, intent, word, detail}`: `stage` is `"done"` when the session
answered with the word, else the first stage in [`STAGES`](#crowsnest.canary.STAGES) that failed.

```pycon
>>> lines = iter(['queued: queued', 'handed: waiting for your yes: open the page'])
>>> run_canary('s', send=lambda s, t: 'i', status=lambda i: next(lines),
...            word='w', sleep=lambda s: None)['stage']
'held'
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
