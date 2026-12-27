# crowsnest.tellings

What a message to the person says, read by rules: its parts, and the kinds of each.

A session’s message is one text with several parts: what it says itself (`body`), what a
lookout relays about another session (`telling`, a paragraph that opens with a time and
the session’s link), and the footer’s `writeback` and `recap`. [`parts()`](#crowsnest.tellings.parts) splits it.
[`kinds_of()`](#crowsnest.tellings.kinds_of) reads which kinds of thing a part holds, by the rules in `RULES`,
and [`reading()`](#crowsnest.tellings.reading) joins the parts into what a list of messages needs.

**A rule is data**: a kind, a version and patterns. A new kind is a new row, and its version
lets it be run alone over old text; a reader that keeps what a rule said keeps the version
beside it ([`READER_VERSION`](#crowsnest.tellings.READER_VERSION) is all of them together).

**Whether a message needs the person has three answers, never two** ([`ASKS`](#crowsnest.tellings.ASKS),
[`CLEAR`](#crowsnest.tellings.CLEAR), [`SILENT`](#crowsnest.tellings.SILENT)): it asks, it says that nothing is needed, or it does not
say. The rules miss some asks, and a missed one costs far more than one shown needlessly
([`COSTS`](#crowsnest.tellings.COSTS)), so *does not say* is never shown as *nothing is needed*.

**What asks is a sentence, not a part** ([`asked_in()`](#crowsnest.tellings.asked_in)): two asks of one paragraph are
two, each with the reply it gives, and only the alternatives of one choice stay together.
A phrase that says nothing is needed, or that something was answered, covers the words it
matches and no others: “nothing needs you except the release” asks.

Pure: no file, no network, no model.

```pycon
>>> found = parts("Merged and live.\n\n> **Write-back:** none: no correction.\n>\n"
...               "> **Recap:** The parser is live. Reply `go on` to start the next one.")
>>> [(p.part, p.text) for p in found]
[('body', 'Merged and live.'), ('writeback', 'none: no correction.'), ('recap', 'The parser is live. Reply `go on` to start the next one.')]
>>> reading(found).asks, reading(found).replies
('asks', ('go on',))
```

### Module Attributes

| [`BODY`](#crowsnest.tellings.BODY)           | The parts of a message.                                                     |
|-----------------------------------------------------------------|-----------------------------------------------------------------------------|
| [`TELLING`](#crowsnest.tellings.TELLING)        | The parts of a message.                                                     |
| [`WRITEBACK`](#crowsnest.tellings.WRITEBACK)      | The parts of a message.                                                     |
| [`RECAP`](#crowsnest.tellings.RECAP)          | The parts of a message.                                                     |
| [`ASKS`](#crowsnest.tellings.ASKS)           | it asks, it says nothing is needed, or neither.                             |
| [`CLEAR`](#crowsnest.tellings.CLEAR)          | it asks, it says nothing is needed, or neither.                             |
| [`SILENT`](#crowsnest.tellings.SILENT)         | it asks, it says nothing is needed, or neither.                             |
| [`NEED`](#crowsnest.tellings.NEED)           | The kind the three answers are about.                                       |
| [`COSTS`](#crowsnest.tellings.COSTS)          | What each error of the reading costs, relative to one row shown needlessly. |
| [`READER_VERSION`](#crowsnest.tellings.READER_VERSION) | what a cache of readings is stamped with.                                   |

### Functions

| [`ask_sentences`](#crowsnest.tellings.ask_sentences)(text)   | The sentences that ask something of the person, links cut to their words.      |
|------------------------------------------------------------------------|--------------------------------------------------------------------------------|
| [`asked_in`](#crowsnest.tellings.asked_in)(text)        | What a text asks of the person, one entry per thing asked, in order.           |
| [`content_words`](#crowsnest.tellings.content_words)(text)   | The words that tell one ask from another, a plural read as its singular.       |
| [`kinds_of`](#crowsnest.tellings.kinds_of)(part)        | The kinds of thing a part holds, by `RULES`.                                   |
| [`parts`](#crowsnest.tellings.parts)(text)           | The parts of a message, in order; what is before the first marker is the body. |
| [`reading`](#crowsnest.tellings.reading)(found)        | What the parts of one message say together.                                    |
| [`replies_in`](#crowsnest.tellings.replies_in)(text)      | `(replies, commands)` a text gives the person to paste, as written.            |

### Classes

| [`Asked`](#crowsnest.tellings.Asked)(text[, replies, commands])               | One thing asked in a text.                                                                                      |
|-------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------|
| [`Part`](#crowsnest.tellings.Part)(part, text[, about, about_url])           | One part of a message.                                                                                          |
| [`Reading`](#crowsnest.tellings.Reading)([asks, kinds, ask, replies, commands]) | What one message says, for a list of messages.                                                                  |
| [`Rule`](#crowsnest.tellings.Rule)(kind, version, when[, unless])            | How one kind is read: any of `when` in a sentence, once the words that an `unless` matches are taken out of it. |

### crowsnest.tellings.ASKS *= 'asks'*

it asks, it says nothing is needed, or neither.

* **Type:**
  Whether a message needs the person

### *class* crowsnest.tellings.Asked(text, replies=(), commands=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One thing asked in a text. `text` is what asks it, as written, links and all;
`replies` are the alternatives of one choice: any of them answers it.

### crowsnest.tellings.BODY *= 'body'*

The parts of a message.

### crowsnest.tellings.CLEAR *= 'clear'*

it asks, it says nothing is needed, or neither.

* **Type:**
  Whether a message needs the person

### crowsnest.tellings.COSTS *: [Mapping](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [float](https://docs.python.org/3/builtins/functions.html#float)]* *= mappingproxy({'ask_shown_needlessly': 1.0, 'ask_not_seen': 20.0, 'ask_read_as_clear': 50.0})*

What each error of the reading costs, relative to one row shown needlessly. PROPOSED:
the person whose attention it is decides. A missed ask waits unseen until somebody asks
again; a message read as *nothing is needed* that did ask is worse, since the page then
says so in words. Rules are judged by these, never by a plain accuracy.

### crowsnest.tellings.NEED *= 'need'*

The kind the three answers are about.

### *class* crowsnest.tellings.Part(part, text, about='', about_url='')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One part of a message. `about` is the session a telling names, with its link.

### crowsnest.tellings.READER_VERSION *= '1:need4'*

what a cache of readings is stamped with.

* **Type:**
  The version of the whole reading

### crowsnest.tellings.RECAP *= 'recap'*

The parts of a message.

### *class* crowsnest.tellings.Reading(asks='silent', kinds=frozenset(), ask=(), replies=(), commands=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What one message says, for a list of messages.

### *class* crowsnest.tellings.Rule(kind, version, when, unless=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

How one kind is read: any of `when` in a sentence, once the words that an
`unless` matches are taken out of it.

### crowsnest.tellings.SILENT *= 'silent'*

it asks, it says nothing is needed, or neither.

* **Type:**
  Whether a message needs the person

### crowsnest.tellings.TELLING *= 'telling'*

The parts of a message.

### crowsnest.tellings.WRITEBACK *= 'writeback'*

The parts of a message.

### crowsnest.tellings.ask_sentences(text)

The sentences that ask something of the person, links cut to their words.

```pycon
>>> ask_sentences("Merged. The release needs your yes. Nothing else needs you.")
('The release needs your yes.',)
>>> ask_sentences("Your yes is recorded.")
()
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### crowsnest.tellings.asked_in(text)

What a text asks of the person, one entry per thing asked, in order.

A sentence asks by the rules, or by giving a reply or a command to paste. The items of
a list that a line announces (“two things wait on you:”) are asked one by one; under a
line that offers a choice they are its alternatives.

```pycon
>>> [(a.text, a.replies) for a in asked_in(
...     "Two things wait on you:\n- The menu: reply `yes to the menu`.\n- The phone test.")]
[('The menu: reply `yes to the menu`.', ('yes to the menu',)), ('The phone test.', ())]
>>> [a.replies for a in asked_in("Reply `menu: left` or `menu: right`.")]
[('menu: left', 'menu: right')]
>>> [a.replies for a in asked_in("Reply `yes to the menu` and `yes to the release`.")]
[('yes to the menu',), ('yes to the release',)]
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Asked`](#crowsnest.tellings.Asked), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### crowsnest.tellings.content_words(text)

The words that tell one ask from another, a plural read as its singular.

```pycon
>>> sorted(content_words("Your two phone tests are still yours: `yes to the menu`."))
['menu', 'phone', 'test']
```

* **Return type:**
  [`frozenset`](https://docs.python.org/3/builtins/stdtypes.html#frozenset)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.tellings.kinds_of(part)

The kinds of thing a part holds, by `RULES`.

* **Return type:**
  [`frozenset`](https://docs.python.org/3/builtins/stdtypes.html#frozenset)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.tellings.parts(text)

The parts of a message, in order; what is before the first marker is the body.

A marker inside a code block is text. A footer loses its quote marks and its rule.

```pycon
>>> [(p.part, p.about) for p in parts(
...     "**09:15** **[parser](https://claude.ai/code/session_1)**: merged.\n\n"
...     "**09:16** The build is green.")]
[('telling', 'parser'), ('telling', '')]
>>> parts("  ")
()
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Part`](#crowsnest.tellings.Part), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### crowsnest.tellings.reading(found)

What the parts of one message say together.

One part that asks makes the message ask; *nothing is needed* counts only when no part
asks, and saying neither is its own answer.

```pycon
>>> reading(parts("Nothing needs you.")).asks, reading(parts("All merged.")).asks
('clear', 'silent')
>>> reading(parts("Nothing new needs you; the key is still the main thing waiting.")).asks
'asks'
```

* **Return type:**
  [`Reading`](#crowsnest.tellings.Reading)

### crowsnest.tellings.replies_in(text)

`(replies, commands)` a text gives the person to paste, as written.

A reply is a code span in a sentence that asks to say it, or alone on its line, and
reads as words: a name, a path or a flag in code is none. A command starts with its
`cd` or is a shell block.

```pycon
>>> replies_in("Reply `yes to both`. The fix is in `parser.py` and `main`.")
(('yes to both',), ())
>>> replies_in("Run this:\n```bash\ncd ~ && make it\n```")
((), ('cd ~ && make it',))
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)], [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]]
