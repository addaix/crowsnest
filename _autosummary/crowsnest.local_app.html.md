# crowsnest.local_app

One local web app for the fleet’s pages, live, installable as an app (#582).

`crowsnest serve` runs [`mk_app()`](#crowsnest.local_app.mk_app) on `127.0.0.1`: the relations page at `/`,
annals’ own app at `/annals/`, the openloops dashboard at `/loops/`, and a web-app
manifest with its icons, so the browser’s “Install as app” makes it a shortcut. Each page
is the other tool’s own, made by its public function per request: nothing is copied, and
none of those tools knows this one exists.

* `/` – `crowsnest.tools.relations_page()`, rendered per request, its navigation
  pointing at the two pages below.
* `/annals/` – `annals.api.mk_app(base_path="/annals", links=...)`, mounted at the
  root (its routes carry their base path), after this app’s own routes.
* `/loops/` – `openloops.tools.dashboard()`, kept [`LOOPS_CACHE_S`](#crowsnest.local_app.LOOPS_CACHE_S) seconds,
  since it asks GitHub; it takes about a minute to make, so a stale copy is served while
  a fresh one is made, and a first visit waits [`LOOPS_FIRST_WAIT_S`](#crowsnest.local_app.LOOPS_FIRST_WAIT_S) at most.
* `/manifest.webmanifest`, `/icon-192.png`, `/icon-512.png`, `/icon.svg`.

Every renderer is a seam (`relations=`, `annals=`, `loops=`); a tool that is not
installed answers its route with a page saying how to install it, never a crash. The app
listens on loopback only: [`check_host()`](#crowsnest.local_app.check_host) refuses any other address unless asked in so
many words (`crowsnest serve --beyond-loopback`), since the pages hold the words of the
owner’s sessions and nothing here asks who is reading. Needs the `local` extra
(`pip install crowsnest[local]`).

```pycon
>>> check_host("127.0.0.1"), check_host("::1"), check_host("localhost")
('127.0.0.1', '::1', 'localhost')
>>> PNG_SIGNATURE == png_icon(8)[:8]
True
```

### Module Attributes

| [`LOOPS_CACHE_S`](#crowsnest.local_app.LOOPS_CACHE_S)      | it asks GitHub, and a reload should not.                                                               |
|---------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------|
| [`LOOPS_FIRST_WAIT_S`](#crowsnest.local_app.LOOPS_FIRST_WAIT_S) | How long a first visit waits for it before being told it is on its way.                                |
| [`MAKING_RELOAD_S`](#crowsnest.local_app.MAKING_RELOAD_S)    | How often a page that is being made reloads itself.                                                    |
| [`MAKE_DEADLINE_S`](#crowsnest.local_app.MAKE_DEADLINE_S)    | How long a page may take to make before a new try starts beside it (a hung `gh`).                      |
| [`ANNALS_PATH`](#crowsnest.local_app.ANNALS_PATH)        | Where annals' routes live; its answers keep its own headers.                                           |
| [`ANNALS_OFF`](#crowsnest.local_app.ANNALS_OFF)         | Why `/annals/` is empty when this app was built without it.                                            |
| [`NAV`](#crowsnest.local_app.NAV)                | The pages' links to each other, as the relations page's `nav` takes them.                              |
| [`PRIVATE_HEADERS`](#crowsnest.local_app.PRIVATE_HEADERS)    | the pages hold the sessions' words, so no browser keeps them on disk and no other site may frame them. |
| [`HEAD_LINKS`](#crowsnest.local_app.HEAD_LINKS)         | the manifest and the icon.                                                                             |
| [`MAX_HUNG`](#crowsnest.local_app.MAX_HUNG)           | each holds a thread and maybe a `gh`; past this, a new try waits for one to end.                       |

### Functions

| [`address`](#crowsnest.local_app.address)(host, port)                           | Where the app answers.                                                                                                                        |
|------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------|
| [`check_host`](#crowsnest.local_app.check_host)(host, \*[, beyond_loopback])       | `host` when it is a loopback address, or when `beyond_loopback` says so; a `ValueError` otherwise.                                            |
| [`dflt_annals`](#crowsnest.local_app.dflt_annals)()                                 | annals' own app, mounted at `/annals`, linking back to the other pages; `None` when annals is not installed.                                  |
| [`dflt_loops`](#crowsnest.local_app.dflt_loops)()                                  | The openloops dashboard, made now (it asks GitHub through `gh`).                                                                              |
| [`dflt_relations`](#crowsnest.local_app.dflt_relations)()                              | The relations page, made now, its navigation pointing at this app's pages.                                                                    |
| [`host_allowed`](#crowsnest.local_app.host_allowed)(header[, allowed])               | Whether a request naming `header` as its host is one this app answers: a loopback name or address, or one of `allowed`.                       |
| [`host_of`](#crowsnest.local_app.host_of)(header)                               | The name in a `Host` header, without its port or brackets, lower-cased; `""` for a header holding a path, query, fragment, user or backslash. |
| [`making_page`](#crowsnest.local_app.making_page)(tool, \*[, every])                | A page saying `tool`'s page is being made; it reloads itself every `every` s.                                                                 |
| [`manifest`](#crowsnest.local_app.manifest)(\*[, name])                          | The web-app manifest: what "Install as app" reads.                                                                                            |
| [`missing_page`](#crowsnest.local_app.missing_page)(tool, \*, extra[, why])          | A page for a route whose tool is not installed here, saying how to install it.                                                                |
| [`mk_app`](#crowsnest.local_app.mk_app)(\*[, relations, loops, annals, ...])   | The local app (#582).                                                                                                                         |
| [`png_icon`](#crowsnest.local_app.png_icon)(size)                                | A `size` square PNG of the app's icon, drawn with the standard library alone.                                                                 |
| [`serve`](#crowsnest.local_app.serve)(\*[, host, port, beyond_loopback, ...]) | Run the app until interrupted; `announce` says where first.                                                                                   |
| [`svg_icon`](#crowsnest.local_app.svg_icon)()                                    | The same icon as SVG, for a browser that takes any size.                                                                                      |
| [`with_head_links`](#crowsnest.local_app.with_head_links)(page[, links])                | `page` with `links` just before its `</head>`, else after `<head>`, else first.                                                               |

### crowsnest.local_app.ANNALS_OFF *= 'annals is not served here: beyond loopback it needs its own login (annals serve)'*

Why `/annals/` is empty when this app was built without it.

### crowsnest.local_app.ANNALS_PATH *= '/annals'*

Where annals’ routes live; its answers keep its own headers.

### crowsnest.local_app.HEAD_LINKS *= '<link rel="manifest" href="/manifest.webmanifest"><link rel="icon" href="/icon.svg" type="image/svg+xml"><link rel="apple-touch-icon" href="/icon-192.png">'*

the manifest and the icon.

* **Type:**
  What the served pages get in their `<head>`

### crowsnest.local_app.LOOPS_CACHE_S *= 60.0*

it asks GitHub, and a reload should not.

* **Type:**
  How long the openloops dashboard is kept

### crowsnest.local_app.LOOPS_FIRST_WAIT_S *= 5.0*

How long a first visit waits for it before being told it is on its way.

### crowsnest.local_app.MAKE_DEADLINE_S *= 600.0*

How long a page may take to make before a new try starts beside it (a hung `gh`).

### crowsnest.local_app.MAKING_RELOAD_S *= 10*

How often a page that is being made reloads itself.

### crowsnest.local_app.MAX_HUNG *= 3*

each holds a
thread and maybe a `gh`; past this, a new try waits for one to end. More than one,
so two runs that never end (a `gh` hung for good) do not freeze the page: it takes
this many before the kept page stays as it is until one ends or the app restarts.

* **Type:**
  The most given-up runs of one page that may still be running (#600)

### crowsnest.local_app.NAV *= (('annals', '/annals/'), ('open loops', '/loops/'), ('relations', '/'))*

The pages’ links to each other, as the relations page’s `nav` takes them.

### crowsnest.local_app.PRIVATE_HEADERS *= {'Cache-Control': 'no-store', 'Content-Security-Policy': "frame-ancestors 'none'", 'X-Frame-Options': 'DENY'}*

the pages hold the
sessions’ words, so no browser keeps them on disk and no other site may frame them.

* **Type:**
  This app’s own answers’ headers (annals’ keep annals’ own)

### crowsnest.local_app.address(host, port)

Where the app answers.

```pycon
>>> address("127.0.0.1", 8765), address("::1", 80)
('http://127.0.0.1:8765/', 'http://[::1]:80/')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.local_app.check_host(host, `*`, beyond_loopback=False)

`host` when it is a loopback address, or when `beyond_loopback` says so; a
`ValueError` otherwise.

```pycon
>>> check_host("0.0.0.0")
Traceback (most recent call last):
...
ValueError: crowsnest serve listens on loopback only: '0.0.0.0' would let others on the network read your sessions' pages, and nothing here asks who they are. Pass --beyond-loopback to mean it.
>>> check_host("0.0.0.0", beyond_loopback=True)
'0.0.0.0'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.local_app.dflt_annals()

annals’ own app, mounted at `/annals`, linking back to the other pages; `None`
when annals is not installed.

### crowsnest.local_app.dflt_loops()

The openloops dashboard, made now (it asks GitHub through `gh`).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.local_app.dflt_relations()

The relations page, made now, its navigation pointing at this app’s pages. It
offers no session’s log: this app does not serve them.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.local_app.host_allowed(header, allowed=())

Whether a request naming `header` as its host is one this app answers: a loopback
name or address, or one of `allowed`. Any other name is a page elsewhere that made
its own name point here (DNS rebinding) and would read the sessions’ words.

```pycon
>>> host_allowed("127.0.0.1:8765"), host_allowed("rebind.attacker.example:8765")
(True, False)
>>> host_allowed("box.lan:8765", ("box.lan",))
True
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.local_app.host_of(header)

The name in a `Host` header, without its port or brackets, lower-cased; `""`
for a header holding a path, query, fragment, user or backslash.

```pycon
>>> host_of("[::1]:8765"), host_of("LocalHost:80"), host_of("a.example"), host_of("")
('::1', 'localhost', 'a.example', '')
>>> host_of("127.0.0.1:8765/annals"), host_of("127.0.0.1:8765?"), host_of("u@localhost")
('', '', '')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.local_app.making_page(tool, `*`, every=10)

A page saying `tool`’s page is being made; it reloads itself every `every` s.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.local_app.manifest(`*`, name="crow's nest")

The web-app manifest: what “Install as app” reads.

```pycon
>>> [i["sizes"] for i in manifest()["icons"]]
['192x192', '512x512', 'any']
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.local_app.missing_page(tool, `*`, extra, why='')

A page for a route whose tool is not installed here, saying how to install it.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.local_app.mk_app(\*, relations=None, loops=None, annals=None, loops_cache_s=60.0, loops_wait_s=5.0, start=<function \_in_thread>, clock=<built-in function monotonic>, name="crow's nest", allowed_hosts=())

The local app (#582). `relations` and `loops` are `() -> html` (defaults:
[`dflt_relations()`](#crowsnest.local_app.dflt_relations), [`dflt_loops()`](#crowsnest.local_app.dflt_loops)); `annals` is annals’ app, whose routes
carry `/annals` (default [`dflt_annals()`](#crowsnest.local_app.dflt_annals); `False`: none). A renderer that
raises answers its route with a 500 page naming the error, never a crash of the app.

Every request, annals’ included, must name a loopback host or one of
`allowed_hosts` ([`host_allowed()`](#crowsnest.local_app.host_allowed): a page elsewhere that points its own name
here gets 400), and this app’s own answers carry [`PRIVATE_HEADERS`](#crowsnest.local_app.PRIVATE_HEADERS) (annals’
keep annals’ headers, decided on the request’s own path, never one the Host built).

### crowsnest.local_app.png_icon(size)

A `size` square PNG of the app’s icon, drawn with the standard library alone.

* **Return type:**
  [`bytes`](https://docs.python.org/3/builtins/stdtypes.html#bytes)

### crowsnest.local_app.serve(\*, host='127.0.0.1', port=8765, beyond_loopback=False, allowed_hosts=(), app=None, run=None, announce=<built-in function print>)

Run the app until interrupted; `announce` says where first. `run` is
`uvicorn.run` unless given (a test passes its own).

Beyond loopback (`beyond_loopback`) the app answers only the names in
`allowed_hosts` besides loopback ones, and annals is left out: annals refuses to be
served open beyond loopback without its own login, and this app has none.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.local_app.svg_icon()

The same icon as SVG, for a browser that takes any size.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.local_app.with_head_links(page, links='<link rel="manifest" href="/manifest.webmanifest"><link rel="icon" href="/icon.svg" type="image/svg+xml"><link rel="apple-touch-icon" href="/icon-192.png">')

`page` with `links` just before its `</head>`, else after `<head>`, else first.

```pycon
>>> with_head_links("<html><head><title>t</title></head></html>", "<L>")
'<html><head><title>t</title><L></head></html>'
>>> with_head_links("<p>no head</p>", "<L>")
'<L><p>no head</p>'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
