# crowsnest.relations_page

The relations graph as a page: one self-contained file, three lenses over one document.

[`crowsnest.relations`](crowsnest.relations.html.md#module-crowsnest.relations) says what relates to what, as data. This module is the half a
person looks at: it puts that document into a page that opens on what waits on that
person (the inbox) and lets everything else be reached from there.

**Three lenses, one document.** The *inbox* lists what waits on the person: the sessions
that ask something of them, most pressing first, and the answers to their own questions
they have not read ([`inbox_answers()`](#crowsnest.relations_page.inbox_answers)). The *map* draws the nodes and links; the
*board* gives one card per place (a repository or a folder). They are three readings of the same
nodes-and-links document, so they never disagree, and a view that cannot be read as a
picture (a small screen, a screen reader) has the same content as a list.

**What the map opens on.** An overview: every live session as a small mark, boxed by
the place it works on (its repository, else the repository its references are about,
else its folder), in alphabetical order so that a place stays where it was. The marks’
colours say which need the owner, which are working and which are done or quiet, so
where the asks are is read at a glance and no name is needed until a mark is tapped or
the view is zoomed. Five more views answer one question each (who waits on the owner is
the Inbox’s *Asks*, not a view: #332): which sessions share a place (*Places*), who started whom (*Family*), who messaged whom (*Talk*), what
clusters around what (*Free*, the one force layout), and *Focus*, which puts any node in
the middle with what is linked to it around it. *Important*, *More* and *Everything*
set how much the views that select show. Derived links are drawn dotted and are off
until switched on.

**On a phone the map is a picture, not a trap.** Under 60rem the page is an ordinary
scrolling document: a layer over the map takes the touches, so a swipe that starts on it
scrolls the page and a tap is passed to the mark under it. *Expand* gives the map the
screen and the gestures (a history entry: Back leaves it). In a wide window the page fits
the window, cannot scroll, and the map takes gestures directly. The rule: the map takes a
gesture only where the page has none to lose. `DESIGN.md` at the repository root is
this page’s design contract, and `tests/test_relations_touch.py` holds it to that with
real touch gestures in a browser.

**Reload asks before it reloads.** The control that shows the snapshot’s time asks the
page’s own address when the copy there was written (the `Last-Modified` its server
sends), and only that. A newer copy is loaded at the same view and place; when there is
none the page says so, with when the one shown was published and how often a new one
usually arrives, in place of reloading the same page and looking broken. Served over
http(s) it also asks once a minute while it is in view, and says when a newer snapshot is
ready. That request to itself is the only one the page makes on its own; a page made
with a console store reads that store (Approvals), and one made with the owner’s phone
board (`pile=`) reads that board’s pile for the count beside its link to the Pile app,
both on the same site.

**The contract** is the report’s: one file, nothing fetched from anywhere else, every string
already sanitised where the document was made (the script only sets text). The drawing
library (Cytoscape.js, MIT, [`LIBRARY`](#crowsnest.relations_page.LIBRARY)) ships in the package and is inlined, with
its licence. Colours are the report’s own tokens, light and dark.

`entry=` is which lens the page opens on ([`ENTRIES`](#crowsnest.relations_page.ENTRIES); the inbox when it is not
given), and `nav=` the links to the owner’s other pages: both are the embedding’s to
choose, so they are arguments and never read from a global.

```pycon
>>> from crowsnest.relations import relations
>>> doc = relations([{'session_id': 'a1', 'label': 'parser', 'cwd': '/w/x', 'project': 'x'}])
>>> page = render_relations_page(doc, nav=[('Everything', '/all/')], entry='inbox')
>>> page.startswith('<!doctype html>'), '"entry": "inbox"' in page, 'href="/all/"' in page
(True, True, True)
>>> '<script src' in page or 'https://' in page.split('<script', 1)[0]
False
```

### Module Attributes

| [`ENTRIES`](#crowsnest.relations_page.ENTRIES)            | The lens a page may open on.                                                                                                                                             |
|---------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`ANSWERS_SHOWN`](#crowsnest.relations_page.ANSWERS_SHOWN)      | How many unread answers the page carries, the newest first.                                                                                                              |
| [`KEPT_SHOWN`](#crowsnest.relations_page.KEPT_SHOWN)         | what the owner saved or archived stays reachable from the inbox's label filters after it has been read.                                                                  |
| [`LIBRARY`](#crowsnest.relations_page.LIBRARY)            | The drawing library inlined into the page, and where its licence is kept.                                                                                                |
| [`LABELS_LIBRARY`](#crowsnest.relations_page.LABELS_LIBRARY)     | The label component (swipe rows, the row menu, the label logic) and the undo toast, inlined like the drawing library; `VENDORED.md` beside them says where each is from. |
| [`DFLT_STALE_MINUTES`](#crowsnest.relations_page.DFLT_STALE_MINUTES) | After how many minutes the page says its document is stale.                                                                                                              |

### Functions

| [`inbox_answers`](#crowsnest.relations_page.inbox_answers)(questions, \*[, shown, ...])   | The owner's unread answers, as the page's inbox lists them.                                                                                                        |
|-----------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`moment`](#crowsnest.relations_page.moment)(text)                                 | An ISO time in Unix seconds, 0 for one that cannot be read, so that a row with no readable time is listed last and never ahead of today's.                         |
| [`render_relations_page`](#crowsnest.relations_page.render_relations_page)(doc, \*[, title, ...]) | `doc` ([`crowsnest.relations.relations()`](crowsnest.relations.html.md#crowsnest.relations.relations)'s document) as one self-contained HTML page. |

### crowsnest.relations_page.ANSWERS_SHOWN *= 50*

How many unread answers the page carries, the newest first. The count it shows is of
all of them; the older ones are in the full record the inbox links to.

### crowsnest.relations_page.DFLT_STALE_MINUTES *= 10*

After how many minutes the page says its document is stale. The page is rendered on a
schedule; one that has not been replaced in this long is not showing the present.

### crowsnest.relations_page.ENTRIES *= ('inbox', 'map', 'hybrid', 'docket', 'board')*

The lens a page may open on. `inbox` is what waits on the owner. `hybrid` (the
first few asks above the map, which the inbox lists itself) and `docket` are former
names of it, still accepted so that a config file which holds one opens the inbox.

### crowsnest.relations_page.KEPT_SHOWN *= 100*

what the owner saved
or archived stays reachable from the inbox’s label filters after it has been read.

* **Type:**
  How many labelled answers the page carries beside the unread ones

### crowsnest.relations_page.LABELS_LIBRARY *= 'labelled-rows.iife.js'*

The label component (swipe rows, the row menu, the label logic) and the undo toast,
inlined like the drawing library; `VENDORED.md` beside them says where each is from.

### crowsnest.relations_page.LIBRARY *= 'cytoscape.min.js'*

The drawing library inlined into the page, and where its licence is kept.

### crowsnest.relations_page.inbox_answers(questions, `*`, shown=50, answer_limit=3000, question_limit=400, labels=None, kept=100)

The owner’s unread answers, as the page’s inbox lists them.

`questions` are question rows that say what the owner’s record holds of each
(`unread`, `probably_unread`, `item`, `rev`: [`crowsnest.report.question_marks()`](crowsnest.report.html.md#crowsnest.report.question_marks)). The result
is `{"rows", "unread", "asked"}`: the `shown` newest unread ones, each with its
question, its answer (the gist when there is one, and the words with their line
breaks, up to `answer_limit`), its session and when; how many are unread in all; and how many
questions there are. Every string goes through the page’s sanitiser, as every string
of the relations document does.

```pycon
>>> found = inbox_answers([
...     {"question": "Why so slow?", "answer": "A low priority.", "state": "answered",
...      "label": "cn", "answered_at": "2026-11-28T13:31:00Z", "unread": True,
...      "item": "q:1", "rev": "r1"},
...     {"question": "Read already?", "answer": "Yes.", "state": "answered"}])
>>> found["unread"], found["asked"], found["rows"][0]["q"], found["rows"][0]["who"]
(1, 2, 'Why so slow?', 'cn')
>>> many = [{"question": f"q{i}", "answered_at": f"2026-11-{i:02}", "unread": True}
...         for i in range(1, 8)]
>>> few = inbox_answers(many, shown=2)
>>> few["unread"], [row["q"] for row in few["rows"]]
(7, ['q7', 'q6'])
```

`labels` is what the owner labelled, by item id ([`crowsnest.labels.of_items()`](crowsnest.labels.html.md#crowsnest.labels.of_items)).
An answer archived at its present revision is out of the unread list and the count;
it and every other labelled answer, read or not, is carried too (the `kept` newest),
with its `labels` and when they were set, so the inbox’s label filters still find it.

```pycon
>>> marks = {"q:6": {"ids": ["archive/done"], "rev": "r6", "at": "2026-12-01T00:00:00Z"},
...          "q:1": {"ids": ["saved"], "rev": "r1", "at": "2026-12-01T00:00:00Z"}}
>>> many = [{"question": f"q{i}", "answered_at": f"2026-11-{i:02}", "unread": i > 1,
...          "item": f"q:{i}", "rev": f"r{i}"} for i in range(1, 8)]
>>> few = inbox_answers(many, shown=2, labels=marks)
>>> few["unread"], [(row["q"], row.get("labels"), row.get("read", False)) for row in few["rows"]]
(5, [('q7', None, False), ('q5', None, False), ('q6', ['archive/done'], False), ('q1', ['saved'], True)])
```

The unread rows come first, the newest first; then the labelled ones.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.relations_page.moment(text)

An ISO time in Unix seconds, 0 for one that cannot be read, so that a row with no
readable time is listed last and never ahead of today’s.

```pycon
>>> moment("1970-01-01T00:01:00Z"), moment("1970-01-01T00:01:00.5"), moment("soon")
(60.0, 60.5, 0.0)
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### crowsnest.relations_page.render_relations_page(doc, `*`, title='crowsnest', entry='inbox', nav=(), current='', stale_minutes=10, every=None, answers=None, questions_href='', console=None, asks=None, reference='', pile='', pile_app='', logs='', machine='', machines=(), copied_asks=())

`doc` ([`crowsnest.relations.relations()`](crowsnest.relations.html.md#crowsnest.relations.relations)’s document) as one self-contained
HTML page.

`entry` is the lens it opens on ([`ENTRIES`](#crowsnest.relations_page.ENTRIES)); a lens named in the page’s
address overrides it, so a link to a view reopens that view (on a page that opens on the
inbox, one that names a view of the map and no lens means the map). `nav` is the links to
show to other pages, as `(label, href)` pairs or a mapping, each opened in the top
window (the page is usually framed); `current` is the label of this page among
them. `stale_minutes` is when the page’s “as of” turns into a warning, and
`every` is how many seconds usually pass between two snapshots, when that is
known: the page says it when asked for a newer snapshot and there is none.

`answers` ([`inbox_answers()`](#crowsnest.relations_page.inbox_answers), whose strings are sanitised: pass nothing else)
are the owner’s unread answers, listed in the inbox under what the sessions ask; `None` leaves that lane out, which is not the
same as an empty one (“nothing unread”). `questions_href` is the address of the
full record of the owner’s questions, linked under them.

`console` is the page’s console store (a [`crowsnest.report.ConsoleStore`](crowsnest.report.html.md#crowsnest.report.ConsoleStore), or
the base address of one): given it, the page has a place named
[`crowsnest.words.APPROVALS`](crowsnest.words.html.md#crowsnest.words.APPROVALS), first among its lenses, that reads the store’s
`intents` while the page is open and lists the messages waiting for the owner’s
yes, each with Approve and Decline, and a count beside its name. Without it the page
asks nothing of anyone and has no such place.

`asks` says, by session node id, what the owner’s record needs to label that
session’s ask: `{"item", "rev", "said"}` and, when it is labelled, `"ids"` and `"at"`
(`crowsnest.tools.relations_page()` builds it). Every inbox row can be labelled
either way; with `asks` and a console store a label is written to the owner’s
record and reaches every device, without them it stays in the browser that set it.
`reference` is the command that prints one item by its id (`crowsnest item`): a
row’s *Copy reference* ends with it, so whoever is handed the line knows where to look.

`pile` is where the owner’s phone board (openloops) is mounted on the same site,
such as `/api/openloops`: given it, the page’s bar ends with Pile, a link to the
Pile app (`pile_app`, default the page the board’s app serves at `<pile>/pile/`)
that carries the way back to this page, with a plain count of the open captures, and
search finds them. The count is read from the board’s `pile.json`, outbox and
receipts by openloops’ own script (`openloops.board.pile_kit()`), inlined, never a
copy; the page writes nothing to the pile.

`machines` are the other machines whose inboxes are on this page
([`crowsnest.inboxes.notices()`](crowsnest.inboxes.html.md#crowsnest.inboxes.notices): each its `name`, `as_of`, `late_after` in
minutes and `error`), and `machine` is this one’s name. With any, every row of the
inbox says which machine it is from, and a line above them names each machine that has
not been heard from in time or whose inbox could not be read. With none, the page says
nothing of machines.

`copied_asks` are the asks (by node id) of sessions this machine has only as a synced
copy of another’s home. A copy leaves the page when its last push is old, which says
nothing of the ask, so the page never says that one was cleared.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
