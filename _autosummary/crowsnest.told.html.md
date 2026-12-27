# crowsnest.told

What one session told the person: its messages in order, and the asks among them.

The page’s Log shows a session’s story: what it said, newest first, and what is still
open. This module makes that record out of one transcript.

**openloops reads the transcript** (`openloops.exchanges.exchanges()`);
[`crowsnest.tellings`](crowsnest.tellings.html.md#module-crowsnest.tellings) reads a message. What is added here:

- which texts were *told*: the last of a turn, and any earlier one that asks, or has a
  lookout’s telling or a footer in it (a lookout reports in the middle of a long turn);
- **an ask is one entry however often it is said** ([`asks_of()`](#crowsnest.told.asks_of)): messages join when
  they give the same reply or command, or when they say the same in like words
  (`_same()`), and the entry keeps every wording. Sharing an issue is not enough, nor
  is a reply that would do for anything (“yes”, “go ahead”);
- what became of it, in four states ([`OPEN`](#crowsnest.told.OPEN), [`ANSWERED`](#crowsnest.told.ANSWERED), [`SETTLED`](#crowsnest.told.SETTLED),
  [`UNSURE`](#crowsnest.told.UNSURE)). **Only plain evidence closes an ask**: a thing typed that is its reply
  > and nothing else, or the closing of the very issue it asked about. A doubt, a word more,
  > and it stays *unsure*, which the page shows as “may still wait”. Silence settles nothing,
  > and neither does a later “nothing needs you”.

The text is a session’s own words and the person’s: it stays on this machine until a page
that is behind the person’s login takes it, through the page’s sanitiser
(`crowsnest.live.publishable_lines()`). Nothing here writes a file.

### Module Attributes

| [`OPEN`](#crowsnest.told.OPEN)     | it names its reply, command or issue, and the person has typed nothing in the session since it was last asked.       |
|-----------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------|
| [`ANSWERED`](#crowsnest.told.ANSWERED) | The person typed the reply after it was last asked, as an answer and not in passing.                                 |
| [`SETTLED`](#crowsnest.told.SETTLED)  | It gives no reply or command, and every issue or pull request it names was closed or merged after it was last asked. |
| [`UNSURE`](#crowsnest.told.UNSURE)   | the page says it *may* still wait.                                                                                   |
| [`FILTERS`](#crowsnest.told.FILTERS)  | what the page and the command offer.                                                                                 |

### Functions

| [`asks_of`](#crowsnest.told.asks_of)(messages, \*[, said, said_elsewhere, ...])   | The asks among the messages, the one asked last first.                  |
|-------------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------|
| [`session_log`](#crowsnest.told.session_log)(messages, asks, \*[, read_to])           | The record of one session as data: `messages` newest first, and `asks`. |
| [`told`](#crowsnest.told.told)(exchanges, \*[, briefed, clean])                | The messages of a session's exchanges (`openloops.exchanges.Exchange`). |
| [`typed`](#crowsnest.told.typed)(exchanges, \*[, briefed])                      | What the person typed in a session, oldest first.                       |

### Classes

| [`Ask`](#crowsnest.told.Ask)(id, text, since, last, said_in[, also, ...])   | One thing asked, however often.   |
|-----------------------------------------------------------------------------------------------------|-----------------------------------|
| [`Message`](#crowsnest.told.Message)(id, at, turn, answers, parts)              | One message to the person.        |
| [`Typed`](#crowsnest.told.Typed)(id, at, text)                                | Something the person typed.       |

### crowsnest.told.ANSWERED *= 'answered'*

The person typed the reply after it was last asked, as an answer and not in passing.

### *class* crowsnest.told.Ask(id, text, since, last, said_in, also=(), state='unsure', replies=(), commands=(), refs=(), settled_at='', settled_by='', typed_after='')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One thing asked, however often. `id` is the first message that asked it, with its
place among what that message asks: it stays the same as the session goes on, and may
change with the version of the rules. `said_in` holds every message, oldest first;
`refs` are the addresses it names.

#### also *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]* *= ()*

what was joined is never hidden.

* **Type:**
  The other ways it was put, newest first

#### typed_after *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

When the person next typed in the session after it was last asked. An unsure ask with
this may well be settled, in words that cannot be matched.

### crowsnest.told.FILTERS *: [Mapping](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Callable](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[Mapping](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)], [bool](https://docs.python.org/3/builtins/functions.html#bool)]]* *= mappingproxy({'asks': <function <lambda>>, 'answers': <function <lambda>>, 'recaps': <function <lambda>>, 'write-backs': <function <lambda>>})*

what the page
and the command offer. A new kind of `crowsnest.tellings.RULES` is a row here.

* **Type:**
  The filters of a session’s log, over the rows [`session_log()`](#crowsnest.told.session_log) makes

### *class* crowsnest.told.Message(id, at, turn, answers, parts)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One message to the person. `id` is its record’s, the same in a forked copy;
`turn` is the prompt it answers, and `answers` whether the person typed that.

### crowsnest.told.OPEN *= 'open'*

it names its reply, command or issue,
and the person has typed nothing in the session since it was last asked.

* **Type:**
  Nobody answered yet, and the ask can be checked

### crowsnest.told.SETTLED *= 'settled'*

It gives no reply or command, and every issue or pull request it names was closed or
merged after it was last asked. One asked again after that asks for something else too.

### *class* crowsnest.told.Typed(id, at, text)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Something the person typed.

### crowsnest.told.UNSURE *= 'unsure'*

the page says it *may* still wait.

* **Type:**
  Everything else

### crowsnest.told.asks_of(messages, \*, said=(), said_elsewhere=(), ref_state=<function <lambda>>)

The asks among the messages, the one asked last first.

`said` is what the person typed in this session, `said_elsewhere` in others (an
answer to a lookout settles it too). `ref_state(url)` is
[`crowsnest.refstate.state_of()`](crowsnest.refstate.html.md#crowsnest.refstate.state_of): what the store knows, `None` when it does not.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Ask`](#crowsnest.told.Ask), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### crowsnest.told.session_log(messages, asks, `*`, read_to='')

The record of one session as data: `messages` newest first, and `asks`.

A message says which of the page’s filters it belongs to (`answers`, `recap`,
`writeback`: one that says there is none does not count), whether it asks, and which
asks it holds. `read_to` is when the last record read was written: an empty list of
asks can only be claimed up to then.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.told.told(exchanges, \*, briefed=False, clean=<class 'str'>)

The messages of a session’s exchanges (`openloops.exchanges.Exchange`).

`briefed`: the first prompt is the brief of the session that started this one, so
the reply to it answers nobody. `clean` is given each message that is told, whole:
a page’s sanitiser must judge a text before it is split into parts.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Message`](#crowsnest.told.Message), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### crowsnest.told.typed(exchanges, `*`, briefed=False)

What the person typed in a session, oldest first.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Typed`](#crowsnest.told.Typed), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]
