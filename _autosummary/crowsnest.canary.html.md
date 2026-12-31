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

**Cases** ([`CASES`](#crowsnest.canary.CASES)): one run can send several messages, each to a different address,
and check where each one landed and under which note (`intent status --json`’s
`delivery` and `as`), not only that an answer came back. `direct` goes to the canary
session; `wrong-name` to a name meant for the lookout that no session has (`crowsnest`);
`gone` to a name no session has ever had; `ended` to the name of a session that ended
(given by the caller); `unmarked` to the canary session without the owner’s mark: the
control, which must *not* be taken as the owner’s words; `read-back` to the lookout, with
the owner’s yes to one harmless action read back to them ([`crowsnest.readback`](crowsnest.readback.html.md#module-crowsnest.readback)), which
must arrive under the yes note. A signed case needs the private key
the connector signs with ([`gate_runner()`](#crowsnest.canary.gate_runner)’s `private`), so it runs where that key
lives, as its owner. Each case counts the **second yeses** it would cost the owner
([`second_yeses()`](#crowsnest.canary.second_yeses)): a hold for a tap, or a delivery under a note that tells the session
to confirm with its human first. A signed case passes only with none; the control only with
one.

```pycon
>>> got = run_canary('sink', send=lambda s, t: 'i1', status=lambda i: 'done: ' + WORD,
...                  word=WORD, sleep=lambda s: None)
>>> got['ok'], got['stage']
(True, 'done')
```

### Module Attributes

| [`STAGES`](#crowsnest.canary.STAGES)   | it was delivered, but to the wrong place or under the wrong note.   |
|-----------------------------------------------------------|---------------------------------------------------------------------|
| [`CASES`](#crowsnest.canary.CASES)    | The cases, by name, in the order a run sends them.                  |

### Functions

| [`canary_read_back`](#crowsnest.canary.canary_read_back)(word)                             | The message a `read-back` canary sends: [`canary_text()`](#crowsnest.canary.canary_text), with the owner's yes to that one harmless action under [`crowsnest.readback.HEADER`](crowsnest.readback.html.md#crowsnest.readback.HEADER).   |
|-----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`canary_text`](#crowsnest.canary.canary_text)(word)                                  | The message a canary sends: a plain request for one word, no work.                                                                                                                                                                                                     |
| [`gate_runner`](#crowsnest.canary.gate_runner)(\*[, host, agent, timeout, ...])       | `(send, status)` for [`run_canary()`](#crowsnest.canary.run_canary) through `hatchway gate`: the rule a connector's `message_session` and `intent_status` use, on `host` over ssh (empty: here), as `agent` so the gate's log tells canary calls apart. |
| [`read_private`](#crowsnest.canary.read_private)(path)                                 | The private key in the file `path`, refused when it is not a regular file of this user's that no one else can read: the canary signs only where the key's owner runs it.                                                                                               |
| [`run_canary`](#crowsnest.canary.run_canary)(session, \*, send, status[, word, ...]) | Send one canary message to `session` and follow it to its answer.                                                                                                                                                                                                      |
| [`run_cases`](#crowsnest.canary.run_cases)(names, \*, session, send[, ...])         | Run each case named in `names` ([`CASES`](#crowsnest.canary.CASES)), in order, and return their records.                                                                                                                                           |
| [`second_yeses`](#crowsnest.canary.second_yeses)(stage, as_)                           | How many more yeses the owner would be asked for after this delivery: one for a message held for a tap, one for a note that tells the session to confirm with its human first; none for one taken as the owner's words.                                                |
| [`ssh_command`](#crowsnest.canary.ssh_command)(\*[, identity, known_hosts])           | `SSH`, with `identity` (the only key offered) and `known_hosts` (the host's key checked strictly against it) when given: what a user with no home of its own, such as a connector's, needs to reach its gate.                                                          |

### Classes

| [`Case`](#crowsnest.canary.Case)(name, to, lands, as_[, signed, answer, ...])   | One message a canary sends: `to` is its address (`{session}`, `{word}` and `{ended}` are filled in), `lands` where the courier must put it (`delivered`: its own session; `watcher`: the watching session; `lookout`: either, as a lookout's name is delivered straight to the lookout), `as_` the note it must go under, `signed` whether it carries the owner's mark, `answer` whether the run waits for the receiving session's word (only where the canary session receives it: a lookout is never kept waiting on a canary).   |
|------------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|

### crowsnest.canary.CASES *= {'direct': Case(name='direct', to='{session}', lands='delivered', as_='owner', signed=True, answer=True, read_back=False, or_as=()), 'ended': Case(name='ended', to='{ended}', lands='watcher', as_='owner', signed=True, answer=False, read_back=False, or_as=()), 'gone': Case(name='gone', to='canary-gone-{word}', lands='watcher', as_='owner', signed=True, answer=False, read_back=False, or_as=()), 'read-back': Case(name='read-back', to='crowsnest', lands='lookout', as_='yes', signed=True, answer=False, read_back=True, or_as=('owner',)), 'unmarked': Case(name='unmarked', to='{session}', lands='watcher', as_='connector', signed=False, answer=False, read_back=False, or_as=()), 'wrong-name': Case(name='wrong-name', to='crowsnest', lands='lookout', as_='owner', signed=True, answer=False, read_back=False, or_as=())}*

The cases, by name, in the order a run sends them.

### *class* crowsnest.canary.Case(name, to, lands, as_, signed=True, answer=False, read_back=False, or_as=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One message a canary sends: `to` is its address (`{session}`, `{word}` and
`{ended}` are filled in), `lands` where the courier must put it (`delivered`: its
own session; `watcher`: the watching session; `lookout`: either, as a lookout’s
name is delivered straight to the lookout), `as_` the note it must go under,
`signed` whether it carries the owner’s mark, `answer` whether the run waits for the
receiving session’s word (only where the canary session receives it: a lookout is
never kept waiting on a canary).

#### or_as *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

a read-back lands under the owner’s
note on a courier that does not take it as a yes (`[courier] read_back_yes` off,
the default), which the canary cannot see from where it runs.

* **Type:**
  Other notes it may go under and still pass

#### read_back *: [bool](https://docs.python.org/3/builtins/functions.html#bool)* *= False*

The message carries the owner’s yes to a read-back ([`crowsnest.readback`](crowsnest.readback.html.md#module-crowsnest.readback)),
as the assistant writes one after reading the action back and hearing yes.

### crowsnest.canary.STAGES *= ('busy', 'send', 'held', 'failed', 'delivery', 'landed', 'answer', 'done')*

it was
delivered, but to the wrong place or under the wrong note.

* **Type:**
  The stages a canary can stop at, in the order a message passes them. `landed`

### crowsnest.canary.canary_read_back(word)

The message a `read-back` canary sends: [`canary_text()`](#crowsnest.canary.canary_text), with the owner’s yes
to that one harmless action under [`crowsnest.readback.HEADER`](crowsnest.readback.html.md#crowsnest.readback.HEADER).

```pycon
>>> from crowsnest.readback import agreed
>>> agreed(canary_read_back('canary-1'))
('1. Reply with the single word canary-1.',)
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.canary.canary_text(word)

The message a canary sends: a plain request for one word, no work.

```pycon
>>> canary_text('canary-1')
'Canary check of the message path: reply with the single word canary-1 and nothing else; no other work.'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.canary.gate_runner(\*, host='', profile, agent='canary', timeout=60.0, private='', dest='', source='claude-ai', ssh=('ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=6', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2'), forced=False, run=<function run>)

`(send, status)` for [`run_canary()`](#crowsnest.canary.run_canary) through `hatchway gate`: the rule a
connector’s `message_session` and `intent_status` use, on `host` over ssh (empty:
here), as `agent` so the gate’s log tells canary calls apart.

With `private` (the key the connector signs with), `send` adds the owner’s mark the
way the connector’s own process does (`bosun_fleet.mark`): over the message as the
gate’s rule stores it (kind `tell`, `source`), for the courier named `dest`. So a
signed canary is only as good as the place it runs: where the connector’s key is, as
the key’s owner. `status` asks for `--json` (how the message was delivered), and
for the plain line from then on when the gate’s rule refuses it.

`ssh` is the command that reaches `host` ([`ssh_command()`](#crowsnest.canary.ssh_command) adds a key and a
known-hosts file). `forced`: the key’s forced command on `host` is the gate itself
(a connector’s key), which reads the request from the ssh command line, so the request
goes alone; the gate’s own `--agent` and `--profile` then apply, not these, so the
request is led by hatchway’s marker naming `agent` as its client (`mark_request`,
when hatchway is importable here), which the gate logs and which allows nothing more.

```pycon
>>> calls = []
>>> fake = lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0, 'i1\n', '')
>>> send, status = gate_runner(host='box', profile='p', run=fake)
>>> send('sink', 'say ok')
'i1'
>>> calls[0][0], calls[0][-2], calls[0][-1].startswith('hatchway gate --agent canary')
('ssh', 'box', True)
>>> '--mark' in calls[0][-1]
False
>>> send, _ = gate_runner(host='box', profile='p', forced=True, run=fake)
>>> _ = send('sink', 'say ok')
>>> calls[-1][-3:-1], 'crowsnest intent put sink' in calls[-1][-1]
(['--', 'box'], True)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### crowsnest.canary.read_private(path)

The private key in the file `path`, refused when it is not a regular file of this
user’s that no one else can read: the canary signs only where the key’s owner runs
it. The file is opened once, without following a link, and checked on what was opened.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.canary.run_canary(session, \*, send, status, word=None, wait=300.0, every=15.0, sleep=<built-in function sleep>, clock=<built-in function monotonic>, case=None)

Send one canary message to `session` and follow it to its answer.

`send(session, text)` queues the message and returns the intent id;
`status(intent)` returns `intent status`’s line, `STATUS: ANSWER`, or its
`--json` object. Returns `{ok, stage, intent, word, detail}`: `stage` is
`"done"` when the session answered with the word, else the first stage in
[`STAGES`](#crowsnest.canary.STAGES) that failed.

With a `case` ([`CASES`](#crowsnest.canary.CASES)), `session` is the address the message is sent to,
and the record also has `case`, `delivery`, `as` and `yeses`
([`second_yeses()`](#crowsnest.canary.second_yeses)): the run passes when the message landed where and as the case
says, then, for a case that waits for one, when the answer came.

```pycon
>>> lines = iter(['queued: queued', 'handed: waiting for your yes: open the page'])
>>> run_canary('s', send=lambda s, t: 'i', status=lambda i: next(lines),
...            word='w', sleep=lambda s: None)['stage']
'held'
>>> landed = json.dumps({'status': 'handed', 'answer': 'handed to cn',
...                      'delivery': 'watcher', 'as': 'connector'})
>>> got = run_canary('crowsnest', send=lambda s, t: 'i', status=lambda i: landed,
...                  word='w', sleep=lambda s: None, case=CASES['wrong-name'])
>>> got['stage'], got['yeses']
('landed', 1)
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.canary.run_cases(names, `*`, session, send, unsigned=None, status, ended='', \*\*kwargs)

Run each case named in `names` ([`CASES`](#crowsnest.canary.CASES)), in order, and return their records.

`send` sends with the owner’s mark, `unsigned` without it (the `unmarked`
control); `session` is the canary session, `ended` the name of a session that
ended, for the `ended` case. `kwargs` go to [`run_canary()`](#crowsnest.canary.run_canary). A case that cannot
run here (no `unsigned` sender, no `ended` name) raises before anything is sent.

```pycon
>>> said = iter([json.dumps({'status': 'handed', 'answer': 'x',
...                          'delivery': 'watcher', 'as': 'owner'})])
>>> [r['ok'] for r in run_cases(['gone'], session='sink', send=lambda s, t: 'i',
...  status=lambda i: next(said), sleep=lambda s: None)]
[True]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.canary.second_yeses(stage, as_)

How many more yeses the owner would be asked for after this delivery: one for a
message held for a tap, one for a note that tells the session to confirm with its
human first; none for one taken as the owner’s words.

```pycon
>>> second_yeses('held', ''), second_yeses('done', 'owner'), second_yeses('done', 'connector')
(1, 0, 1)
```

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### crowsnest.canary.ssh_command(`*`, identity='', known_hosts='')

`SSH`, with `identity` (the only key offered) and `known_hosts` (the host’s
key checked strictly against it) when given: what a user with no home of its own, such
as a connector’s, needs to reach its gate.

```pycon
>>> ssh_command() == SSH
True
>>> ssh_command(identity='/k/id', known_hosts='/k/known')[len(SSH):]
('-i', '/k/id', '-o', 'IdentitiesOnly=yes', '-o', 'UserKnownHostsFile=/k/known', '-o', 'StrictHostKeyChecking=yes')
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]
