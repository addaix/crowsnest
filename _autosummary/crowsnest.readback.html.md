# crowsnest.readback

The owner’s yes to words read back to them, carried inside a message their mark covers.

A message from an owner source (`[courier] owner_sources`) whose mark checks
([`crowsnest.ownermark`](crowsnest.ownermark.html.md#module-crowsnest.ownermark)) proves where it came from: the connector that holds the
owner’s key sent exactly these words. It does not say that the owner heard them. When the
assistant in that conversation reads an action back to the owner word for word and they
say yes, it puts that read-back in the message under [`HEADER`](#crowsnest.readback.HEADER), one action a line.
The mark then covers the very words the owner agreed to, and [`agreed()`](#crowsnest.readback.agreed) finds them.

What that proves, and what it does not:

- **Proved:** the words, the read-back included, left the connector’s own process signed
  with the key only it holds, and nobody changed a letter since. No local process and no
  other session can make or alter such a message.
- **Not proved:** that the owner heard the read-back or said yes. The assistant writes
  both the read-back and the message, so a conversation steered by a page it read could
  write them too. What covers that remainder is outside this module (the assistant’s own
  rule that authority comes only from the owner’s words in the conversation, the hourly
  limit, the record each delivery leaves, and, where the owner chooses it, a tap in their
  own app before the connector sends).

A session handed such a message, or a copy passed on by another session, checks it itself
with `crowsnest intent verify ID` ([`verify()`](#crowsnest.readback.verify)): the check runs in its own process,
against the public key in its own machine’s config, so a peer’s word is never the proof.

```pycon
>>> text = "Do it.\n\nRead back to them, and they said yes:\n1. merge #3\n2. deploy it"
>>> agreed(text)
('1. merge #3', '2. deploy it')
>>> agreed("no read-back here")
()
```

### Module Attributes

| [`HEADER`](#crowsnest.readback.HEADER)    | The line a message's read-back follows, exactly (letter case and spaces around it aside).   |
|------------------------------------------------------------|---------------------------------------------------------------------------------------------|
| [`MAX_LINES`](#crowsnest.readback.MAX_LINES) | a batch, never a whole document.                                                            |

### Functions

| [`agreed`](#crowsnest.readback.agreed)(text)                                      | The actions the owner said yes to, as the message lists them under [`HEADER`](#crowsnest.readback.HEADER): every non-empty line after the first header line, up to the next empty line or the end; `()` when there is no header, nothing under it, a second header, or more than [`MAX_LINES`](#crowsnest.readback.MAX_LINES) lines (a read-back that cannot be told apart is none).   |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`made_at`](#crowsnest.readback.made_at)(mark)                                     | When `mark` says it was made (UTC), or `None` for something that is no mark.                                                                                                                                                                                                                                                                                                                                          |
| [`verify`](#crowsnest.readback.verify)(doc, \*, owner_sources, owner_keys[, ...]) | Whether `doc` (an intent as the store holds it) is the owner's, proven by its mark here, and what it covers: `{"verified", "why", "source", "signed_at", "age_hours", "kind", "session", "home", "text", "agreed"}`.                                                                                                                                                                                                  |

### crowsnest.readback.HEADER *= 'Read back to them, and they said yes:'*

The line a message’s read-back follows, exactly (letter case and spaces around it
aside). The assistant writes it; a message that spells it otherwise has no read-back,
and is taken as any message from the owner is: the dear error is a yes read where
none was given, never one missed.

### crowsnest.readback.MAX_LINES *= 50*

a batch, never a whole document.

* **Type:**
  The most actions one read-back may list

### crowsnest.readback.agreed(text)

The actions the owner said yes to, as the message lists them under [`HEADER`](#crowsnest.readback.HEADER):
every non-empty line after the first header line, up to the next empty line or the
end; `()` when there is no header, nothing under it, a second header, or more than
[`MAX_LINES`](#crowsnest.readback.MAX_LINES) lines (a read-back that cannot be told apart is none).

```pycon
>>> agreed("Read back to them, and they said yes:\n- one\n- two\n\nmore text")
('- one', '- two')
>>> agreed("Read back to them, and they said yes:\n\n- one")
()
>>> agreed("Read back to them, and they said yes:\n- one\nRead back to them, and they said yes:\n- two")
()
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### crowsnest.readback.made_at(mark)

When `mark` says it was made (UTC), or `None` for something that is no mark.

```pycon
>>> made_at('1.20261231T183105Z.' + '0' * 32 + '.' + 'A' * 86).isoformat()
'2026-12-31T18:31:05+00:00'
>>> made_at('nope') is None
True
```

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.readback.verify(doc, `*`, owner_sources, owner_keys, dest='', now=None, max_age=None, taken_as=None, intent='')

Whether `doc` (an intent as the store holds it) is the owner’s, proven by its mark
here, and what it covers: `{"verified", "why", "source", "signed_at", "age_hours",
"kind", "session", "home", "text", "agreed"}`.

`verified` is true only when the document’s source is an owner source with a key in
`owner_keys`, its mark is that key’s signature over these exact fields, for
`dest`, with `taken_as` (a nonce to the intent id the courier first saw it on and
when, `None` for one it never saw) the courier took this very mark for `intent`,
this document’s id, and that was at most `max_age` before `now` (default
[`crowsnest.ownermark.MAX_AGE`](crowsnest.ownermark.html.md#crowsnest.ownermark.MAX_AGE), from signing without `taken_as`: a yes is acted
on the day it was given): a copy of a
signed message under another id, or one the courier never saw, is not verified.
`kind`, `session` and `home` are the signed ones, so the reader sees whom the
yes was for. `text` is the text the mark covers (the screen’s `marked_text` when it
rewrote it), and `agreed` its read-back ([`agreed()`](#crowsnest.readback.agreed)), only when verified. Never
raises.

```pycon
>>> verify({'source': 'claude-ai', 'text': 'hi'}, owner_sources=['claude-ai'],
...        owner_keys={})['why']
'no owner key for claude-ai on this machine'
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
