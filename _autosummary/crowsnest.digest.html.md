# crowsnest.digest

The digest: what the person has to do, one card per ask, as Markdown (#213).

`triage`’s *needs you* group answers “which sessions mention a person”. Measured on one
machine, 69 sessions sat there, many writing `none (...)` as their open question,
others pointing only at issues since closed, and one `manual-task` issue under four or
five sessions: perhaps 30 distinct asks behind 69 rows. The digest regroups the same rows
by what is asked:

1. **Blocked now**: sessions whose live status is `waiting` (a prompt is open), from
   every triage group, each with its link or its `crowsnest open` line.
2. **One card per open issue or pull request** the asks name, every session waiting on
   it listed under it, each line that names it quoted once.
3. **Asks that name no open issue**, one card per session.
4. **Finished sessions** (when `finished=` is given: [`crowsnest.guard.finished()`](crowsnest.guard.html.md#crowsnest.guard.finished))
   and the one command that closes them.
5. **Not actually waiting**, folded: a session all of whose lines say they ask for
   nothing ([`asks_nothing()`](#crowsnest.digest.asks_nothing), the whole line) or name only closed or merged issues.

Each *line* of an ask is placed on its own, because a ledger writes one item per line.
The references are read with [`crowsnest.links.resolve()`](crowsnest.links.html.md#crowsnest.links.resolve) (markdown links, URLs,
`owner/repo#N`, a bare `#N` against the session’s own repository), one card per
[`crowsnest.links.identity()`](crowsnest.links.html.md#crowsnest.links.identity) (`/issues/5` and `/pull/5` are one), and their state
from [`crowsnest.refstate`](crowsnest.refstate.html.md#module-crowsnest.refstate)’s store: the digest never fetches. A reference whose state
is unknown counts as open and says so, so nothing is folded away on a guess.

Every string from a ledger, a transcript or an issue title goes through the page’s own
[`crowsnest.egress.Sanitizer`](crowsnest.egress.html.md#crowsnest.egress.Sanitizer) (credentials withheld, home paths shortened, HTML
escaped), and a markdown link to anything but `http(s)` is defused: the digest is made
to be published.

Seams: `ref_state=` (`(url) -> {state, title} | None`), `resolve=` (`(text,
context) -> links`).

### Module Attributes

| [`NO_ASK`](#crowsnest.digest.NO_ASK)            | one of these words, then nothing or only a reason (`none (all landed)`, `Nothing.`, `n/a: done`).   |
|--------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------|
| [`REASON_WORDS`](#crowsnest.digest.REASON_WORDS)      | A reason longer than this many words is read as an ask, unless it is in brackets.                   |
| [`NOT_WAITING_SHOWN`](#crowsnest.digest.NOT_WAITING_SHOWN) | How much of an ask that is not waiting any more the digest quotes.                                  |
| [`DONE`](#crowsnest.digest.DONE)              | Issue states that mean done.                                                                        |
| [`MAX_REFS_PER_LINE`](#crowsnest.digest.MAX_REFS_PER_LINE) | How many references one line may put on cards (`links.resolve` caps at 12 itself).                  |

### Functions

| [`ask_text`](#crowsnest.digest.ask_text)(row)                                      | What a row asks, as one text.                                                                                                                                                                                 |
|-----------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`asks_nothing`](#crowsnest.digest.asks_nothing)(line)                                 | Whether `line` asks for nothing: a [`NO_ASK`](#crowsnest.digest.NO_ASK) word, then nothing, a reason in brackets, or a short reason that neither addresses the person nor orders anything. |
| [`asks_of`](#crowsnest.digest.asks_of)(row)                                       | A row's asks, one string each: its verdict's asks, else its reason or wait.                                                                                                                                   |
| [`canonical`](#crowsnest.digest.canonical)(url)                                     | An issue or pull request URL with any fragment or sub-page cut; `""` for anything else.                                                                                                                       |
| [`clean`](#crowsnest.digest.clean)(text)                                        | One string, safe to publish in Markdown: the page's sanitiser, then any link to something other than `http(s)` defused.                                                                                       |
| [`collect`](#crowsnest.digest.collect)(triage, \*[, ref_state, resolve])          | `triage`'s rows sorted into the digest's sections (see the module docstring).                                                                                                                                 |
| [`digest`](#crowsnest.digest.digest)(triage, \*[, finished, ref_state, ...])     | [`collect()`](#crowsnest.digest.collect) then [`render()`](#crowsnest.digest.render): the whole digest from a `triage` result.                                           |
| [`lines_of`](#crowsnest.digest.lines_of)(ask)                                      | An ask's lines, each one placed on its own (a ledger writes one item per line).                                                                                                                               |
| [`named_repos`](#crowsnest.digest.named_repos)(triage, \*[, resolve])                 | Every `owner/repo` the asks name, for a refresh of their states before a digest.                                                                                                                              |
| [`refs_of`](#crowsnest.digest.refs_of)(row, text, \*[, resolve])                  | The issue and pull request URLs `text` names, once each.                                                                                                                                                      |
| [`render`](#crowsnest.digest.render)(found, \*[, finished, made_at, title, ...]) | The digest as Markdown, one line per paragraph.                                                                                                                                                               |

### crowsnest.digest.DONE *= frozenset({'closed', 'merged'})*

Issue states that mean done.

### crowsnest.digest.MAX_REFS_PER_LINE *= 200*

How many references one line may put on cards (`links.resolve` caps at 12 itself).

### crowsnest.digest.NOT_WAITING_SHOWN *= 160*

How much of an ask that is not waiting any more the digest quotes.

### crowsnest.digest.NO_ASK *= re.compile('^\\\\W\*(none|nothing|no longer needs (you|anything)|not a question|n/a|no open questions?|no manual[- ]task( needed)?)\\\\s\*(?P<rest>[.:;,(—-].\*)?$', re.IGNORECASE)*

one of these words, then nothing or only a reason
(`none (all landed)`, `Nothing.`, `n/a: done`). Never a line that goes on to ask
(`nothing works without your token`): hiding a real ask is the expensive error. The
reason (`rest`) is judged by [`asks_nothing()`](#crowsnest.digest.asks_nothing).

* **Type:**
  A line that asks for nothing

### crowsnest.digest.REASON_WORDS *= 6*

A reason longer than this many words is read as an ask, unless it is in brackets.

### crowsnest.digest.ask_text(row)

What a row asks, as one text.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.digest.asks_nothing(line)

Whether `line` asks for nothing: a [`NO_ASK`](#crowsnest.digest.NO_ASK) word, then nothing, a reason in
brackets, or a short reason that neither addresses the person nor orders anything.

```pycon
>>> [asks_nothing(t) for t in ('none (all landed)', 'Nothing.', 'n/a: done')]
[True, True, True]
>>> [asks_nothing(t) for t in ('Nothing: send me the token', 'None. Pay the invoice.',
...                            'none; should I squash?', 'nothing works without you')]
[False, False, False, False]
>>> [asks_nothing(t) for t in ("N/A - Grant me access", "None. Deploy prod.",
...                            "Nothing: token pls", "none: ship it")]
[False, False, False, False]
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.digest.asks_of(row)

A row’s asks, one string each: its verdict’s asks, else its reason or wait.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.digest.canonical(url)

An issue or pull request URL with any fragment or sub-page cut; `""` for
anything else.

```pycon
>>> canonical('https://github.com/o/r/issues/5#issuecomment-1')
'https://github.com/o/r/issues/5'
>>> canonical('https://github.com/o/r/pull/5/files')
'https://github.com/o/r/pull/5'
>>> canonical('https://github.com/o/r/commit/abc1234')
''
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.digest.clean(text)

One string, safe to publish in Markdown: the page’s sanitiser, then any link to
something other than `http(s)` defused.

```pycon
>>> clean('a "q" <b> [x](javascript:alert(1)) [y](https://e.org)')
'a "q" &lt;b&gt; [x]\\(javascript:alert(1)) [y](https://e.org)'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.digest.collect(triage, \*, ref_state=<function \_dflt_ref_state>, resolve=<function \_dflt_resolve>)

`triage`’s rows sorted into the digest’s sections (see the module docstring).

A *needs you* row blocked on a prompt is in section 1 and its asks still go on their
cards, or, when they name no open issue, in section 3 (#404); any other group’s blocked
row is in section 1 only.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.digest.digest(triage, \*, finished=None, ref_state=<function \_dflt_ref_state>, resolve=<function \_dflt_resolve>, title='What waits for you')

[`collect()`](#crowsnest.digest.collect) then [`render()`](#crowsnest.digest.render): the whole digest from a `triage` result.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.digest.lines_of(ask)

An ask’s lines, each one placed on its own (a ledger writes one item per line).

```pycon
>>> lines_of('  first o/r#1' + chr(10) * 2 + '- second, none of it' + chr(10))
['first o/r#1', '- second, none of it']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.digest.named_repos(triage, \*, resolve=<function \_dflt_resolve>)

Every `owner/repo` the asks name, for a refresh of their states before a digest.

```pycon
>>> row = {'verdict': {'asks': [{'text': 'see o/r#1 and x/y#2'}]}}
>>> named_repos({'groups': {'needs_you': [row]}}, resolve=lambda t, c: [
...     {'url': 'https://github.com/o/r/issues/1'}, {'url': 'https://github.com/x/y/pull/2'}])
['o/r', 'x/y']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.digest.refs_of(row, text, \*, resolve=<function \_dflt_resolve>)

The issue and pull request URLs `text` names, once each.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.digest.render(found, `*`, finished=None, made_at='', title='What waits for you', notes=(), card_of=None)

The digest as Markdown, one line per paragraph.

`card_of(url)` is a card’s stored synthesis ([`crowsnest.cards.card_for()`](crowsnest.cards.html.md#crowsnest.cards.card_for)); when
given, each issue’s card opens with what to do, the recommendation, the command and
the browser steps it holds. `None` (the default) shows the asks alone.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
