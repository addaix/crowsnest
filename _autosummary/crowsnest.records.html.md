# crowsnest.records

crowsnest’s items as records for a retrieval index, so a search across tools finds them.

The page has its own search box, over what the page holds (the relations page’s script).
Searching across tools (“the session that was fixing the parser”, “the message I was
asked to approve yesterday”) is an index’s job, and an index takes any package’s records
through a named callable. This is that callable:

```default
ir register crowsnest --records crowsnest.records:records \
    --metadata-keys kind,short_id,title,session,project,time,state,link
```

One record per session (what it is called, what it last asked or said, where it works)
and one per message that waits, or waited, for its owner’s approval. Each is
`{id, text, kind, short_id, title, session, project, time, state, link}`:

- `id` is the item’s own (a session’s node id, an intent’s id), minted where the item
  was made, so a rebuild finds the same record;
- `text` is what an index reads: the title, then the words;
- `kind` is `session`, `ask` (a session that waits on its owner) or `approval`,
  and `answer` (a question the owner asked, with the reply) only when `kinds` names it:
  its words are the owner’s own;
- `short_id` is what a person can say or type of the id;
- `state` is where it stands (`needs_you`, `working`, `exited`…; `pending`,
  `approved`, `declined`, `expired`… for an approval);
- `link` opens the item on the page people open (`[courier] approve_url`), built here
  and nowhere else: whoever shows a result shows this link and composes none. Without
  that page in the config it is `""`.

`state` takes these values: for a session its triage group (`needs_you`, `working`,
`safe_to_close`, `unclassified`…), or `exited` once it has ended; for an approval
what became of it (`pending`, `approved`, `declined`, `expired`, `withdrawn`…);
for an answer `unread`, `read`, `unanswered` or `pending`.

Nothing is asked of a model, and nothing is written. Every text passes the check the
page’s own text passes ([`crowsnest.live.publishable()`](crowsnest.live.html.md#crowsnest.live.publishable): credential-shaped text is
withheld): a session’s words where the relations document was made, a message’s words
here. A settled message is exported with its words, as the page’s log shows them, so
that a search finds what became of it.

```pycon
>>> doc = {"nodes": [
...     {"id": "session:0a1b2c3d-1111", "type": "session", "data": {
...         "label": "parser", "group": "needs_you", "ask": "keep the old grammar?",
...         "project": "toolkit", "said_at": "2026-01-01T11:00:00Z"}},
...     {"id": "session:9f8e7d6c-2222", "type": "session", "data": {
...         "label": "docs-sweep", "status": "exited", "project": "docs"}},
...     {"id": "repo:acme/toolkit", "type": "repo", "data": {"label": "toolkit"}}]}
>>> held = [{"id": "20260101T111400Z-3f9a1c2e", "short": "3f9a", "kind": "tell",
...          "session": "parser", "text": "Rebase the branch.", "source": "voice",
...          "asked_at": "2026-01-01T11:14:00Z", "state": "pending"}]
>>> rows = list(records(page="https://x/crowsnest/", doc=doc, approvals=held))
>>> [(r["kind"], r["short_id"], r["title"], r["state"]) for r in rows]
[('ask', '0a1b2c3d', 'parser', 'needs_you'), ('session', '9f8e7d6c', 'docs-sweep', 'exited'), ('approval', '3f9a', 'Message to parser', 'pending')]
>>> rows[0]["link"], rows[2]["link"]
('https://x/crowsnest/#sel=session%3A0a1b2c3d-1111', 'https://x/crowsnest/#approvals/20260101T111400Z-3f9a1c2e')
>>> "keep the old grammar?" in rows[0]["text"] and rows[0]["text"].startswith("parser")
True
>>> set(rows[0]) == {"id", "text", *METADATA_KEYS}
True
```

### Module Attributes

| [`METADATA_KEYS`](#crowsnest.records.METADATA_KEYS)   | The record fields that are filters in an index (`ir`'s `metadata_keys`).   |
|------------------------------------------------------------------|----------------------------------------------------------------------------|

### Functions

| [`item_link`](#crowsnest.records.item_link)(page, kind, item)                      | The address of one item on `page` (the page people open), or `""` without one.   |
|---------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------|
| [`records`](#crowsnest.records.records)(\*[, page, config, doc, approvals, ...]) | One record per session and per approval, for a retrieval index (see the module). |

### crowsnest.records.METADATA_KEYS *= ('kind', 'short_id', 'title', 'session', 'project', 'time', 'state', 'link')*

The record fields that are filters in an index (`ir`’s `metadata_keys`).

### crowsnest.records.item_link(page, kind, item)

The address of one item on `page` (the page people open), or `""` without one.

An approval is `<page>/#approvals/<id>` ([`crowsnest.intents.approval_link()`](crowsnest.intents.html.md#crowsnest.intents.approval_link));
a session, or what it asks, is `<page>/#sel=<node id>`, which opens its details; an
answer is `<page>/?answer=<id>`. The page takes `?<kind>=<id>` for every kind (an
approval by its whole id, the others also by its start), and where it holds no such item
it opens its search on the id.

```pycon
>>> item_link("https://x/crowsnest", "session", "session:ab-12")
'https://x/crowsnest/#sel=session%3Aab-12'
>>> item_link("https://x/crowsnest/", "approval", "key-1"), item_link("", "ask", "s")
('https://x/crowsnest/#approvals/key-1', '')
>>> item_link("https://x/crowsnest/#approvals", "session", "session:ab-12")
'https://x/crowsnest/#sel=session%3Aab-12'
>>> item_link("https://x/crowsnest", "answer", "0f-1")
'https://x/crowsnest/?answer=0f-1'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.records.records(`*`, page=None, config=None, doc=None, approvals=None, answers=None, all_homes=True, kinds=None)

One record per session and per approval, for a retrieval index (see the module).

`page` is the address of the page people open, which the links are made from
(default: the config’s `[courier] approve_url`). `doc` is a relations document
(default: `crowsnest.tools.relations()` of every home, read now); `approvals`
are the messages with an approval record (default: the courier’s own copy of the
store on this machine, [`crowsnest.intents.approvals()`](crowsnest.intents.html.md#crowsnest.intents.approvals)). `kinds` keeps only
records of those kinds (`session`, `ask`, `approval`, `answer`); asked for
approvals alone, the sessions are not read at all, which is the slow part. Answers come
only when `kinds` names them (`answers`: rows of `crowsnest.tools.questions()`
with their `item` id, default read now).

* **Return type:**
  [`Iterator`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterator)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]
