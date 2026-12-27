# crowsnest.page_server

The crow’s nest page server: the pages each machine pushes, and the page’s document store.

`mk_app(...)` returns a self-contained FastAPI app (needs the `server` extra:
`pip install crowsnest[server]`). It renders nothing: each machine runs `crowsnest
publish` on a schedule and puts its page into a data directory; this app hands the files
back and says how old each is, so a frontend can tell “nothing changed” from “that machine
is asleep”. Authentication is the host’s concern (enlace mounts it behind its own); pass
`auth=` (a FastAPI dependency) to guard every route here instead.

Two layouts, one per generation:

* the **legacy host** (`legacy_host`, default `mac`): the page at `<root>/index.html`
  and its store at `<root>/db`, served at the unprefixed routes. The Mac’s launchd job
  writes there, and its rendered pages carry `/api/crowsnest` as their store URL.
* **every other host**: `<hosts>/<host>/index.html` and `<hosts>/<host>/db`, served
  under `/hosts/<host>/`. A host exists once its directory does: the machine’s own
  publisher creates it, never a web request. Each host keeps its own store, so attention
  ids never need a host in them.

The store is plain JSON files at `<store>/<collection>/<id>.json` (the Mac’s courier
rsyncs the same tree both ways). The page may only write what the reader does:
`attention` by id (PUT, rewritten in place, and only over the `version` it read when
it says so with `If-Match`: a check that holds between the requests of one server
process, so run one) and `intents` by append (POST); `live`
and `console` are written only by the courier. The protocol is
[`crowsnest.report.ConsoleStore`](crowsnest.report.html.md#crowsnest.report.ConsoleStore).

Beside its page a machine may push `relations.html` (the map of its sessions), served at
`/relations`. It may also push a folder of read-only session pages, one per session
(`<session id>.html`, no script), to `<root>/sessions/`; they are served at
`/sessions/<session id>.html` and every answer of that route, 404 included, carries
`SESSION_PAGE_HEADERS`: they are the words of the owner’s sessions. There is no
listing, share or token route.

Beside its page a machine may also push `claims/card-<session id>.json`, one **card** per
session that claimed an issue (`crowsnest publish` with `[gh_claims] resolver` set,
ADR 0002). `/claims/<session id>` is the resolver a public claim comment links to: it
finds the card on whichever host pushed it and shows who the session is, where it runs,
what it holds, and the commands that check on it, message it or resume it. Its answers
carry `SESSION_PAGE_HEADERS` too.

Data directories resolve at request time: an explicit keyword argument wins, then the
environment variable (`CROWSNEST_PAGE`, `CROWSNEST_STORE`, `CROWSNEST_HOSTS`,
`CROWSNEST_SESSIONS`, `CROWSNEST_LEGACY_HOST`), then `~/.local/share/crowsnest_page`.

Endpoints: GET /health · GET /hosts · GET /stamp · GET /page · GET /relations ·
GET /docs/{c} · GET /docs/{c}/{id} · PUT /docs/{c}/{id} · POST /docs/{c} · GET
/sessions/{name} · GET /logs/{name} · GET /claims/{session_id}, and the seven stamp-to-POST ones again under `/hosts/{host}/`.

```pycon
>>> sorted(COLLECTIONS)
['attention', 'console', 'intents', 'live']
>>> bool(SESSION_PAGE_RE.match('abc-1.html')), bool(SESSION_PAGE_RE.match('../x.html'))
(True, False)
```

### Module Attributes

| [`SPENT_AFTER`](#crowsnest.page_server.SPENT_AFTER)    | How long a document that only says "no label any more" is kept when the store is full.                                                     |
|-----------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------|
| [`VERSION_HEADER`](#crowsnest.page_server.VERSION_HEADER) | a proxy that compresses the answer rewrites that one, and the next `If-Match` would never hold.                                            |
| [`LOG_RE`](#crowsnest.page_server.LOG_RE)         | A session's log, or one day of it ([`crowsnest.session_logs`](crowsnest.session_logs.html.md#module-crowsnest.session_logs)). |

### Functions

| [`mk_app`](#crowsnest.page_server.mk_app)(\*[, root, page, store, hosts, ...])   | The page server, as a FastAPI app.                                             |
|------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------|
| [`render_card`](#crowsnest.page_server.render_card)(card, \*, host)                   | The resolver page for one session's card (`crowsnest.ghclaims.session_cards`). |

### crowsnest.page_server.LOG_RE *= re.compile('log-[A-Za-z0-9_-]{1,150}(?:\\\\.\\\\d{4}-\\\\d\\\\d-\\\\d\\\\d)?\\\\.json', re.ASCII)*

A session’s log, or one day of it ([`crowsnest.session_logs`](crowsnest.session_logs.html.md#module-crowsnest.session_logs)).

### crowsnest.page_server.SPENT_AFTER *= datetime.timedelta(days=90)*

How long a document that only says “no label any more” is kept when the store is full. A
machine that has not read the store for longer keeps the label it knew, so: a season.

### crowsnest.page_server.VERSION_HEADER *= 'x-doc-version'*

a proxy that compresses the
answer rewrites that one, and the next `If-Match` would never hold.

* **Type:**
  Where a read says the document’s version. Not `ETag`

### crowsnest.page_server.mk_app(`*`, root=None, page=None, store=None, hosts=None, sessions=None, logs=None, legacy_host=None, auth=None, max_body_bytes=65536, max_docs_per_collection=5000, session_page_headers=None, title="crow's nest", page_key=None, mark_destination=None)

The page server, as a FastAPI app.

Every data directory is a keyword; `None` means the environment variable, else the
default under `root` (itself `~/.local/share/crowsnest_page`). They resolve per
request, so a test or a running process may change the environment.

* **Parameters:**
  * **root** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`PathLike`](https://docs.python.org/3/library/os.html#os.PathLike) | [`None`](https://docs.python.org/3/builtins/constants.html#None)) – the data root; the others default beneath it.
  * **page** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`PathLike`](https://docs.python.org/3/library/os.html#os.PathLike) | [`None`](https://docs.python.org/3/builtins/constants.html#None)) – the legacy host’s page file (`$CROWSNEST_PAGE`, `<root>/index.html`).
  * **store** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`PathLike`](https://docs.python.org/3/library/os.html#os.PathLike) | [`None`](https://docs.python.org/3/builtins/constants.html#None)) – the legacy host’s store (`$CROWSNEST_STORE`, `<root>/db`).
  * **hosts** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`PathLike`](https://docs.python.org/3/library/os.html#os.PathLike) | [`None`](https://docs.python.org/3/builtins/constants.html#None)) – one subdirectory per other host (`$CROWSNEST_HOSTS`, `<root>/hosts`).
  * **sessions** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`PathLike`](https://docs.python.org/3/library/os.html#os.PathLike) | [`None`](https://docs.python.org/3/builtins/constants.html#None)) – the folder of session pages (`$CROWSNEST_SESSIONS`, `<root>/sessions`).
  * **logs** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`PathLike`](https://docs.python.org/3/library/os.html#os.PathLike) | [`None`](https://docs.python.org/3/builtins/constants.html#None)) – the folder of the sessions’ logs (`$CROWSNEST_LOGS`, `<root>/logs`),
    which `[relations] logs_to` fills.
  * **legacy_host** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)) – the host served at the unprefixed routes (`$CROWSNEST_LEGACY_HOST`, `mac`).
  * **auth** ([`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable) | [`None`](https://docs.python.org/3/builtins/constants.html#None)) – a FastAPI dependency run before every route (raise `HTTPException` to refuse).
  * **max_body_bytes** ([`int`](https://docs.python.org/3/builtins/functions.html#int)) – the largest request body accepted (413 above it).
  * **max_docs_per_collection** ([`int`](https://docs.python.org/3/builtins/functions.html#int)) – the most documents a collection may hold (507 past it).
  * **session_page_headers** ([`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)) – the headers on every session-page answer (ADR-0033 by default).
  * **title** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – the app’s title.
  * **page_key** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)) – 

    the page’s private key (`$CROWSNEST_PAGE_KEY`), 32 bytes in base64.
    With one, an `approve` posted to `intents` is signed with it (an
    [`crowsnest.ownermark`](crowsnest.ownermark.html.md#module-crowsnest.ownermark) mark over its fields and the intent it names), which a
    > courier configured with `[courier] page_key` requires before it sends a held
    > message under the owner’s note (#494). The key never leaves this process; without
    > it nothing is signed. Signing needs the `marks` extra (`crowsnest[server,marks]`), and
    > the key protects only if no session user can read this process’s environment.
  * **mark_destination** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)) – the courier its approvals are for (`$CROWSNEST_MARK_DEST`),
    that courier’s `[courier] mark_destination`: a mark made for it counts nowhere
    else (#510). Empty: made for none, as before.

### crowsnest.page_server.render_card(card, `*`, host)

The resolver page for one session’s card (`crowsnest.ghclaims.session_cards`).

Every string is escaped; the only links are a claude.ai session link and GitHub issue
or PR URLs of the exact shapes expected, so a card cannot carry a link elsewhere.

```pycon
>>> page = render_card({'session_id': 'abcd-1', 'name': '<b>fixer</b>', 'live': True,
...     'status': 'busy', 'link': 'javascript:alert(1)', 'claims': [
...     {'url': 'https://github.com/o/r/issues/7', 'state': 'claimed', 'live': True,
...      'until': '2026-12-09T10:00:00Z'}]}, host='mac')
>>> '&lt;b&gt;fixer' in page, 'javascript' in page, 'o/r#7' in page
(True, False, True)
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
