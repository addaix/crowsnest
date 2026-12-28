# crowsnest.intents

Queue a console intent from the command line, and read back what became of it (#192).

The page queues an intent by posting `{kind, session, home, text, at, status: "queued"}`
to its console store, whose server files it as `<root>/intents/<id>.json` under an id
like `20260925T071500Z-1a2b3c4d`. [`put()`](#crowsnest.intents.put) writes the same file, with the same fields
and the same kind of id, into a store on this machine, so [`crowsnest.courier.tick()`](crowsnest.courier.html.md#crowsnest.courier.tick)
carries it exactly as it carries a button’s, with no change to the courier. [`status()`](#crowsnest.intents.status)
reads one back as a fixed shape: a status word from [`STATUSES`](#crowsnest.intents.STATUSES) and one sanitised line.

**Who may call** [`put()`](#crowsnest.intents.put): it wakes a session (`ask`, `tell`, `start`) with text
the caller chose, so it is a dispatch, not a read. A confined surface (hatchway’s gate)
should offer [`status()`](#crowsnest.intents.status) freely and [`put()`](#crowsnest.intents.put) only behind its own confirmation. The
text travels on stdin at the command line, never in argv, and is bounded as the server
bounds a page’s request (`MAX_DOC_BYTES`).

**What** [`status()`](#crowsnest.intents.status) **returns** goes back to whoever asked, possibly a voice model, so
it is never free-form: the status is one word of a fixed vocabulary (anything else in a
document reads as `unknown`), and the answer is put through the page’s sanitiser and
clipped to one line of `crowsnest.courier.ANSWER_LIMIT` characters. The intent’s own
text is never echoed back.

An idempotency key (#180) makes a retried [`put()`](#crowsnest.intents.put) return the intent the first call
queued instead of queueing a second: a keyed intent’s id is derived from its key
([`keyed_id()`](#crowsnest.intents.keyed_id)), and the file is created only if absent, so two calls racing with one
key queue one intent. A retry must say the same thing: the same key with another kind,
session or text is refused, never silently mapped to the first.

A session’s answer can quote that session’s work, so [`status()`](#crowsnest.intents.status) also drops every
control, format and private-use character (Unicode Cc, Cf, Co) before clipping.

**The hourly limit queues, it never refuses** (#288). `max_per_hour`
pins a source’s limit on the intent (`rate`); the courier, the store’s one consumer,
releases that source’s messages oldest first, at most that many in any hour, and keeps
the rest waiting with their place in the queue as their status line. [`put()`](#crowsnest.intents.put) refuses
only when `QUEUE_HOURS` hours’ worth already wait, so a flood stays bounded. The
owner changes a source’s limit with [`limit()`](#crowsnest.intents.limit): lowering (`0` pauses) applies at the
courier’s next tick, raising waits for the owner’s Approve on the page, like a held message.

**The budget** (tw_platform#742). The courier publishes the limits the owner set into the
store ([`LIMITS_DOC`](#crowsnest.intents.LIMITS_DOC)), so [`put()`](#crowsnest.intents.put) on another machine counts against the limit in
force. [`budget()`](#crowsnest.intents.budget) says how many of a source’s messages are left this hour and when
the next frees up; [`budget_line()`](#crowsnest.intents.budget_line) words it as the last line of a sender’s answer,
asking the assistant to warn the owner when few are left and, at [`BATCH_LEFT`](#crowsnest.intents.BATCH_LEFT), to
offer to batch further requests into one message to the lookout.

**Held actions.** [`hold_action()`](#crowsnest.intents.hold_action) lets another tool on this machine put something it
holds for the owner (a post it will not publish unasked, say) on the page’s Approvals:
a `kind: action` document naming one of the commands the owner configured
(`[courier.actions]`). Its key is a secret and never enters the store: it waits in the
courier’s own key folder on this machine. Approve makes the courier run that command with
the key and the text ([`crowsnest.courier.tick()`](crowsnest.courier.html.md#crowsnest.courier.tick) states the contract); Decline,
expiry and the page’s withdrawal run nothing. [`put()`](#crowsnest.intents.put) never writes one (`action` is
not in [`KINDS`](#crowsnest.intents.KINDS)), and neither it nor [`limit()`](#crowsnest.intents.limit) takes the source `action`, so a
confined surface that offers only [`put()`](#crowsnest.intents.put) cannot queue an action or pass for one.

### Module Attributes

| [`KINDS`](#crowsnest.intents.KINDS)         | the ones handed to a session, then the two the courier answers itself.                                                                                                                                                                               |
|----------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`STATUSES`](#crowsnest.intents.STATUSES)      | Every status an intent can have, in the order it goes through them.                                                                                                                                                                                  |
| [`LIMITS_DOC`](#crowsnest.intents.LIMITS_DOC)    | The document, in the store's `console` collection, where the courier publishes the hourly limits the owner set (`{"limits": {source: {"per_hour", "at"}}}`), so a sender on another machine counts against the limit in force, not only its own pin. |
| [`BATCH_LEFT`](#crowsnest.intents.BATCH_LEFT)    | How many messages left this hour make the budget line ask the assistant to offer batching (several requests in one message to the lookout, which forwards each).                                                                                     |
| [`ACTION_SOURCE`](#crowsnest.intents.ACTION_SOURCE) | The source a held action is queued under when its caller names none.                                                                                                                                                                                 |
| [`MARK`](#crowsnest.intents.MARK)          | What a mark looks like ([`crowsnest.ownermark`](crowsnest.ownermark.html.md#module-crowsnest.ownermark)), checked before it is stored.                                                                                               |
| [`HELD_FIELDS`](#crowsnest.intents.HELD_FIELDS)   | The fixed shape of one held intent, as [`held()`](#crowsnest.intents.held) lists it (#137).                                                                                                                                      |

### Functions

| [`action_id`](#crowsnest.intents.action_id)(name, key)                             | The id of the action `name` held for `key`, derived as [`keyed_id()`](#crowsnest.intents.keyed_id) derives a keyed intent's: the same every time, so queueing it again finds the first.                                                                                            |
|---------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`approval_link`](#crowsnest.intents.approval_link)(page, intent)                      | The address of one approval: `page` (the page people open) followed by `#approvals/<intent id>`, which that page lands on; `""` when no page is named.                                                                                                                                             |
| [`approvals`](#crowsnest.intents.approvals)(\*, store[, page])                     | Every intent that has an approval record, waiting or settled, oldest first.                                                                                                                                                                                                                        |
| [`approvals_in_force`](#crowsnest.intents.approvals_in_force)(store)                        | The sources whose messages the courier holds for the owner's tap, as it last published them in the store (`approve_sources` in [`LIMITS_DOC`](#crowsnest.intents.LIMITS_DOC)), or `None` when it has published none (a courier older than #561, or none yet).                        |
| [`budget`](#crowsnest.intents.budget)(source, \*, store, pinned[, now])         | How much of `source`'s hourly limit is left: `{source, per_hour, used, left, frees_at}`, and `per_minute` (the burst limit) when there is one.                                                                                                                                                     |
| [`budget_line`](#crowsnest.intents.budget_line)(budget, \*[, warn_left, batch_left]) | The one line a sender's answer ends with: what is left this hour, and what the assistant should do about it, worded to be said aloud in one short sentence.                                                                                                                                        |
| [`bursts_in_force`](#crowsnest.intents.bursts_in_force)(store)                           | The per-minute burst limits the courier last published (`{source or "*": n}`), `{}` when none.                                                                                                                                                                                                     |
| [`held`](#crowsnest.intents.held)(\*, store[, page])                          | The intents waiting for the owner's tap on the page, oldest first (#137).                                                                                                                                                                                                                          |
| [`hold_action`](#crowsnest.intents.hold_action)(name, key, text, \*, store[, ...])   | Hold the action `name` for the owner's Approve on the page; its record.                                                                                                                                                                                                                            |
| [`keyed_id`](#crowsnest.intents.keyed_id)(key)                                    | The id of the intent queued with idempotency key `key`: the same on every retry.                                                                                                                                                                                                                   |
| [`limit`](#crowsnest.intents.limit)(source, per_hour, \*, store[, by, now])    | Ask the courier to set `source`'s hourly limit to `per_hour`; the record.                                                                                                                                                                                                                          |
| [`limit_text`](#crowsnest.intents.limit_text)(source, per_hour)                     | What a limit request says, on the owner's card: the courier applies only one whose words are exactly these.                                                                                                                                                                                        |
| [`limits_in_force`](#crowsnest.intents.limits_in_force)(store)                           | The hourly limits the owner set, per source, as the courier last published them in the store ([`LIMITS_DOC`](#crowsnest.intents.LIMITS_DOC)); `{}` when it has published none.                                                                                                       |
| [`mark`](#crowsnest.intents.mark)(kind, session[, text, now, dest])           | The owner's mark for the intent [`put()`](#crowsnest.intents.put) would store from the same arguments, signed with `private` (#486): what an owner source's own writer adds as `--mark`.                                                                                      |
| [`page_base`](#crowsnest.intents.page_base)(page)                                  | `page` (the address people open) ready to take a fragment: whatever follows a `#` dropped, and a path that ends in `/`; `""` when no page is named.                                                                                                                                                |
| [`put`](#crowsnest.intents.put)(kind, session[, text, idempotency_key, ...]) | Queue one intent in the console store at `store`, as the page would; its record.                                                                                                                                                                                                                   |
| [`queued`](#crowsnest.intents.queued)(\*, store[, source])                      | The messages waiting behind their source's hourly or burst limit, oldest first (#435): what [`held()`](#crowsnest.intents.held) is for the ones waiting for a tap, so a sender that lost an id can find it and [`withdraw()`](#crowsnest.intents.withdraw) it. |
| [`short_id`](#crowsnest.intents.short_id)(intent)                                 | The few characters of an intent's id a person can say or type: the start of its random tail (ids begin with a time, which many share).                                                                                                                                                             |
| [`show`](#crowsnest.intents.show)(intent, \*, store)                          | One intent whole: `{"id", "kind", "session", "home", "source", "asked_at", "text", "status", "answer"}`, or `None` when `store` has no such document.                                                                                                                                              |
| [`status`](#crowsnest.intents.status)(intent, \*, store[, now])                 | What became of one intent: `{"id", "status", "answer"}`, a fixed shape, plus `delivery` and `as` once the courier delivered it (below).                                                                                                                                                            |
| [`withdraw`](#crowsnest.intents.withdraw)(intent, \*, store[, source, now])       | Queue the withdrawal of a message still waiting; `{"id", "doc", "reused"}`.                                                                                                                                                                                                                        |

### Exceptions

| [`ActionTextDiffers`](#crowsnest.intents.ActionTextDiffers)   | A card already waits for this action and key, with another text: nothing was changed (`intent hold` exits 4).   |
|----------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------|

### crowsnest.intents.ACTION_SOURCE *= 'action'*

The source a held action is queued under when its caller names none.

### *exception* crowsnest.intents.ActionTextDiffers

Bases: [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

A card already waits for this action and key, with another text: nothing was
changed (`intent hold` exits 4).

### crowsnest.intents.BATCH_LEFT *= 2*

How many messages left this hour make the budget line ask the assistant to offer
batching (several requests in one message to the lookout, which forwards each).

### crowsnest.intents.HELD_FIELDS *= ('id', 'short', 'kind', 'session', 'home', 'text', 'source', 'asked_at', 'expires_at', 'link', 'action')*

The fixed shape of one held intent, as [`held()`](#crowsnest.intents.held) lists it (#137).

### crowsnest.intents.KINDS *= ('ask', 'tell', 'start', 'recap', 'refresh')*

the ones handed to a session, then the two the courier answers itself.

* **Type:**
  The page’s kinds

### crowsnest.intents.LIMITS_DOC *= 'limits'*

The document, in the store’s `console` collection, where the courier publishes the
hourly limits the owner set (`{"limits": {source: {"per_hour", "at"}}}`), so a
sender on another machine counts against the limit in force, not only its own pin.

### crowsnest.intents.MARK *= re.compile('^1\\\\.\\\\d{8}T\\\\d{6}Z\\\\.[0-9a-f]{32}\\\\.[A-Za-z0-9_-]{86}\\\\Z')*

What a mark looks like ([`crowsnest.ownermark`](crowsnest.ownermark.html.md#module-crowsnest.ownermark)), checked before it is stored.

### crowsnest.intents.STATUSES *= ('queued', 'handed', 'done', 'failed')*

Every status an intent can have, in the order it goes through them.

### crowsnest.intents.action_id(name, key)

The id of the action `name` held for `key`, derived as [`keyed_id()`](#crowsnest.intents.keyed_id) derives
a keyed intent’s: the same every time, so queueing it again finds the first.

```pycon
>>> action_id('post', 'k1') == action_id('post', 'k1') != action_id('post', 'k2')
True
>>> action_id('post', 'k1').startswith(ACTION_PREFIX)
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.intents.approval_link(page, intent)

The address of one approval: `page` (the page people open) followed by
`#approvals/<intent id>`, which that page lands on; `""` when no page is named.

```pycon
>>> approval_link("https://x/crowsnest/", "key-1")
'https://x/crowsnest/#approvals/key-1'
>>> approval_link("https://x/crowsnest/#approvals", "key-1"), approval_link("", "key-1")
('https://x/crowsnest/#approvals/key-1', '')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.intents.approvals(`*`, store, page='')

Every intent that has an approval record, waiting or settled, oldest first.

Each is a [`held()`](#crowsnest.intents.held) row ([`HELD_FIELDS`](#crowsnest.intents.HELD_FIELDS)) plus `state` (`pending`,
`approved`, `declined`, `expired`, `withdrawn`…), `delivery` (what the
courier last made of it), `decided_at` (`""` while it waits) and `at` (when
the intent was queued, for one that was settled before it was ever asked about). [`held()`](#crowsnest.intents.held) is
the ones still waiting; this is for whoever must find one after it was settled, such
as a search that should lead to what became of it.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.intents.approvals_in_force(store)

The sources whose messages the courier holds for the owner’s tap, as it last
published them in the store (`approve_sources` in [`LIMITS_DOC`](#crowsnest.intents.LIMITS_DOC)), or `None`
when it has published none (a courier older than #561, or none yet).

Display only, like [`limits_in_force()`](#crowsnest.intents.limits_in_force): it decides what a sender is told, never
what the courier holds.

```pycon
>>> import tempfile, json, pathlib
>>> root = pathlib.Path(tempfile.mkdtemp())
>>> approvals_in_force(root) is None
True
>>> (root / 'console').mkdir()
>>> _ = (root / 'console' / 'limits.json').write_text(json.dumps({'approve_sources': []}))
>>> approvals_in_force(root)
()
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.intents.budget(source, `*`, store, pinned, now=None)

How much of `source`’s hourly limit is left: `{source, per_hour, used, left,
frees_at}`, and `per_minute` (the burst limit) when there is one.

`per_hour` is the limit in force ([`limits_in_force()`](#crowsnest.intents.limits_in_force)), else `pinned` (the
sender’s own pin). `used` counts the source’s messages queued in the last hour,
the ones just sent included, `left` what remains before a message waits its turn,
and `frees_at` (a UTC datetime, or `None` when none was sent this hour) when the
next one frees up: an hour after the oldest message that still holds a place.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.intents.budget_line(budget, `*`, warn_left=None, batch_left=2)

The one line a sender’s answer ends with: what is left this hour, and what the
assistant should do about it, worded to be said aloud in one short sentence.

`warn_left` is how few left make it tell the owner (default: a quarter of the
limit, at least one more than `batch_left`); at `batch_left` or fewer it also
offers to batch further requests into one message to the lookout.

```pycon
>>> from datetime import datetime, timezone
>>> at = datetime(2026, 12, 5, 13, 5, tzinfo=timezone.utc)
>>> b = dict(source='claude-ai', per_hour=20, used=3, left=17, frees_at=at)
>>> budget_line(b)
'Budget: 17 of 20 messages left this hour; the next frees at 13:05 UTC.'
>>> budget_line({**b, 'used': 16, 'left': 4})[:62]
'Budget: 4 of 20 messages left this hour; the next frees at 13:'
>>> 'Tell the owner' in budget_line({**b, 'used': 16, 'left': 4})
True
>>> 'lookout' in budget_line({**b, 'used': 18, 'left': 2})
True
>>> budget_line({**b, 'per_hour': 0, 'left': 0})[:35]
'Budget: messages from here are paus'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.intents.bursts_in_force(store)

The per-minute burst limits the courier last published (`{source or "*": n}`),
`{}` when none. Display only; a value that is not a whole number from 0 (that
source has none, whatever `"*"` says) to `MAX_LIMIT` is ignored.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`int`](https://docs.python.org/3/builtins/functions.html#int)]

### crowsnest.intents.held(`*`, store, page='')

The intents waiting for the owner’s tap on the page, oldest first (#137).

Each is `{id, short, kind, session, home, text, source, asked_at, expires_at,
link, action}` ([`HELD_FIELDS`](#crowsnest.intents.HELD_FIELDS); `action` is a held action’s name, `""` for
a message), the text exactly as it will be delivered, stripped of
control characters only. `short` is what a person can say of the id
([`short_id()`](#crowsnest.intents.short_id)); `link` is that approval’s address on `page` (the page people
open, as `[courier] approve_url` names it; [`approval_link()`](#crowsnest.intents.approval_link)), so whoever lists
them can hand the link over without composing it, and `""` without a page. What the owner then does (Approve or Decline on the page) shows in
[`status()`](#crowsnest.intents.status): `handed` with `waiting for approval`, then `handed` with
`delivered to ...` or `failed` with `declined` / `not approved in time`. An
intent past its `expires_at` is listed until the courier next ticks and settles it.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.intents.hold_action(name, key, text, `*`, store, now=None, approve_url='')

Hold the action `name` for the owner’s Approve on the page; its record.

`name` must be one of the actions the courier carrying `store` on this machine
runs (`crowsnest.courier.check_courier()`: it says so at each tick), `key` the
thing it is about (1 to 200 of A-Z a-z 0-9 \_ . : -, starting with a letter or a
digit), and `text` what the owner reads on the card and the command gets on stdin
once approved. Writes `{kind: "action", session: "", home: "", text,
action: {name, courier}, at, status: "queued", source: "action"}` under
[`action_id()`](#crowsnest.intents.action_id), created only if absent; `courier` is the id of the courier that
carries `store` here (read from its marker), the only courier that will hold, run
or settle it: any other courier carrying the same store leaves it alone.

Holding the same name and key again looks at the first one’s status before its
text: settled (`done` or `failed`), its record is returned, whatever the text;
waiting with the same text, it is returned `reused`; waiting with another text,
[`ActionTextDiffers`](#crowsnest.intents.ActionTextDiffers) is raised and nothing is changed.

**The key is a secret** (whoever holds it can make the tool act): it never enters the
store. It is kept in the store’s key folder
(`crowsnest.courier.action_keys_dir()`), on this machine, which is why the store
and the courier must be here; the courier removes it once the action is settled for
good, and this function removes the one it wrote when the document could not be.
No message this function raises carries it.

Returns `{"id", "doc", "reused", "link", "status"}`: `status` is the document’s
(`queued`, `handed` while it waits for the tap or its run, `done` or `failed`
once settled); `link` is the card’s address on `approve_url`
([`approval_link()`](#crowsnest.intents.approval_link)), `""` without one. A document names a command only through
`name`: which command runs is the courier’s config’s to say, never the document’s.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.intents.keyed_id(key)

The id of the intent queued with idempotency key `key`: the same on every retry.

```pycon
>>> keyed_id('k-1') == keyed_id('k-1') != keyed_id('k-2')
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.intents.limit(source, per_hour, `*`, store, by=None, now=None)

Ask the courier to set `source`’s hourly limit to `per_hour`; the record.

Writes a `LIMIT` document the courier’s next tick applies. Lowering, and `0`
(pause: nothing from `source` is released, its messages keep waiting), take effect
at once; raising is held for the owner’s Approve on the page, exactly as a held
message is, so no sender, connector or session can raise a limit by itself. `by`
is the source of the request (as [`put()`](#crowsnest.intents.put)’s `source`), shown on the card. The
limit stays until changed again; [`status()`](#crowsnest.intents.status) on the id says what became of it.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.intents.limit_text(source, per_hour)

What a limit request says, on the owner’s card: the courier applies only one whose
words are exactly these.

```pycon
>>> limit_text('claude-ai', 0)
"set claude-ai's hourly message limit to 0 (pause)"
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.intents.limits_in_force(store)

The hourly limits the owner set, per source, as the courier last published them
in the store ([`LIMITS_DOC`](#crowsnest.intents.LIMITS_DOC)); `{}` when it has published none.

Only display and counting read it: the courier enforces its own copy, so a document
written here by anyone else changes what a sender is told, never what is released.
A value that is not a whole number from 0 to `MAX_LIMIT` is ignored.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`int`](https://docs.python.org/3/builtins/functions.html#int)]

### crowsnest.intents.mark(kind, session, text='', `*`, source, private, now=None, dest='')

The owner’s mark for the intent [`put()`](#crowsnest.intents.put) would store from the same arguments,
signed with `private` (#486): what an owner source’s own writer adds as `--mark`.
`dest` names the courier it is for (its `[courier] mark_destination`): a courier
with another destination, or none, refuses it (#510).

The mark covers the fields as [`put()`](#crowsnest.intents.put) stores them (the session split from its
home, the text stripped), so a mark made here checks for the document put writes.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.intents.page_base(page)

`page` (the address people open) ready to take a fragment: whatever follows a
`#` dropped, and a path that ends in `/`; `""` when no page is named.

```pycon
>>> page_base("https://x/crowsnest"), page_base("https://x/crowsnest/#approvals")
('https://x/crowsnest/', 'https://x/crowsnest/')
>>> page_base("https://x/crowsnest/?host=a#lens=map"), page_base("  ")
('https://x/crowsnest/?host=a', '')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.intents.put(kind, session, text='', `*`, store, idempotency_key=None, source=None, max_per_hour=None, mark=None, now=None)

Queue one intent in the console store at `store`, as the page would; its record.

`session` is the session’s name as the page shows it, or `name@home` for one in
another home (`refresh` takes none: pass `""`). Returns `{"id", "doc",
"reused"}`; `reused` is true when `idempotency_key` found an intent already
queued with it, whose id is returned and nothing is written.

`source` says who wrote it (`crowsnest.courier.SOURCE`; none from the command
line, never `console`, which only the page writes), and decides whether the courier may post it straight to its session
(`[courier] deliver_sources`). `max_per_hour` is that source’s hourly limit,
pinned on the intent (`RATE`); it needs a `source`. The courier releases the
source’s messages oldest first within it, so a message past the limit waits its turn
(`waits` in the record is true when the last hour’s count already reached it). It is
refused only when `QUEUE_HOURS` times the limit already wait. A retry that finds
its keyed intent is never refused.

`mark` is the owner’s mark its source’s writer made for exactly this intent
([`mark()`](#crowsnest.intents.mark), #486), stored as it is: the courier checks it, never this function.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.intents.queued(`*`, store, source=None)

The messages waiting behind their source’s hourly or burst limit, oldest first
(#435): what [`held()`](#crowsnest.intents.held) is for the ones waiting for a tap, so a sender that lost an
id can find it and [`withdraw()`](#crowsnest.intents.withdraw) it.

Each is `{id, short, kind, session, source, asked_at, answer}` (`answer` is the
courier’s status line, which says its place in the queue). `source` limits the list
to one source, as [`withdraw()`](#crowsnest.intents.withdraw) does. A document counts when it is still
`queued` and its answer starts with `QUEUE_MARK`; the text is left out, since
whoever withdraws needs the id and the place, not the words.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.intents.short_id(intent)

The few characters of an intent’s id a person can say or type: the start of its
random tail (ids begin with a time, which many share).

```pycon
>>> short_id("20261205T111400Z-3f9a1c2e"), short_id("key-a6ee0a8f"), short_id("plain")
('3f9a', 'a6ee', 'plai')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.intents.show(intent, `*`, store)

One intent whole: `{"id", "kind", "session", "home", "source", "asked_at", "text",
"status", "answer"}`, or `None` when `store` has no such document.

`text` is every line of it, without control characters; every other value is one
short line. `status` and `answer` are [`status()`](#crowsnest.intents.status)’s, and `source` is `""`
when the document names no valid one, as `asked_at` is. For a session that was handed
the intent as one clipped line (`crowsnest watch`, #830); [`status()`](#crowsnest.intents.status) never says
the text.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.intents.status(intent, `*`, store, now=None)

What became of one intent: `{"id", "status", "answer"}`, a fixed shape, plus
`delivery` and `as` once the courier delivered it (below).

`status` is one of [`STATUSES`](#crowsnest.intents.STATUSES), `unknown`, or `missing` (no such document);
`answer` is one sanitised line, the courier’s or a session’s answer when there is
one, else `WAITING`’s line for the status. A message the courier has not
settled (queued, or held) also says when the courier last ran, once that is more
than `COURIER_LATE` ago (#561): nothing moves while it does not run.

Once the courier has delivered it, two more keys say how (the canary reads them):
`delivery`, `delivered` (to its session) or `watcher` (to the watching session),
and `as`, the note it went under ([`crowsnest.switchboard.NOTE_KINDS`](crowsnest.switchboard.html.md#crowsnest.switchboard.NOTE_KINDS): `owner`
is taken as the owner’s words, `connector` is weighed and confirmed: a second yes).
Each only when the message was handed or answered and the document holds one of those
words. The courier writes them; whoever else can write the store could too, so they
say what happened, never who may act.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.intents.withdraw(intent, `*`, store, source=None, now=None)

Queue the withdrawal of a message still waiting; `{"id", "doc", "reused"}`.

The courier’s next tick settles `intent` as `withdrawn` (status `failed`, nothing
sent), provided it is then still queued or waiting for the owner’s tap, and that
`source` is the source that queued it (`None` is the message’s own sender, whose
source it is given; never `console`, the page’s, #501). Checked here so the
caller hears why at once, and again by the courier, which alone decides. Withdrawing
twice reuses the first document (its id is derived from the intent’s), whose
`status` then says whether that one was applied.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
