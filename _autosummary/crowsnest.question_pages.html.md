# crowsnest.question_pages

Read-only pages of the sessions that hold an answer you have not read (#235).

A card of *Your questions* links to the session, never to the answer, and not at all once
the session has exited. This module makes the page it can link to: for each session with an
answer probably unread (or a question put off to Later), the transcript rendered by
`openloops.session_page.session_page()` as one script-free page, with an anchor on the
turn the question was asked in (`<address>/session-<id>.html#t-<prompt id>`).

**A rendered session is the most private thing this package publishes** (ADR-016 in
openloops, and the rules of the design note):

- off unless `[questions] pages = true` *and* the config names where they go and the
  address they are served at; the destination is the person’s, never a default, never an
  artifact or a share;
- only sessions that need one: a session whose questions have left the register has its
  page removed on the next run, and the folder is replaced whole, never appended to;
- every file is named `session-<id>.html`, and that name is the only thing a sync ever
  deletes at the destination: the report, the questions page and anything else that lives
  beside them cannot match it;
- prompts and replies only (what `session_page` leaves in), credential-shaped text
  withheld and counted by it; nothing from a page goes to any model;
- the page’s store keeps ids, never text, as it does for every question.

Three seams, one keyword each: `render` (`transcript path, focus -> html`; default
`session_page`), `locate` (`row -> Path | None`, where its transcript is) and `root`
(where the pages are kept before they are sent).

### Functions

| [`dflt_root`](#crowsnest.question_pages.dflt_root)()                      | `<data dir>/questions/pages`: where the pages are made before they are sent.                                                                    |
|-----------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------|
| [`link`](#crowsnest.question_pages.link)(rows, pages, \*, href)      | `rows` with `read_url` on each whose session has a page (`pages` are the page names that exist): `<href><name>.html#` the turn's anchor.        |
| [`page_name`](#crowsnest.question_pages.page_name)(home, session_id)      | The page's file name (without the suffix): `session-<home>-<id>` for a named home, so two homes holding the same session id never share a page. |
| [`wanted`](#crowsnest.question_pages.wanted)(rows, marks, \*, locate)  | The sessions that get a page, `{page name: {"focus", "transcript"}}`.                                                                           |
| [`write`](#crowsnest.question_pages.write)(pages, \*[, root, render]) | Render each wanted session into `root` and remove every other page there.                                                                       |

### crowsnest.question_pages.dflt_root()

`<data dir>/questions/pages`: where the pages are made before they are sent.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### crowsnest.question_pages.link(rows, pages, `*`, href)

`rows` with `read_url` on each whose session has a page (`pages` are the page
names that exist): `<href><name>.html#` the turn’s anchor. A row of any other session
is returned as it was.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.question_pages.page_name(home, session_id)

The page’s file name (without the suffix): `session-<home>-<id>` for a named
home, so two homes holding the same session id never share a page.

```pycon
>>> page_name("", "ab-1"), page_name("work", "ab-1"), page_name("a b/c", "x")
('session-ab-1', 'session-work-ab-1', 'session-a_b_c-x')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.question_pages.wanted(rows, marks, `*`, locate)

The sessions that get a page, `{page name: {"focus", "transcript"}}`.

`marks` are what the person’s record says of each row (`crowsnest.report.
question_marks()`, in the same order). A session is wanted when a question of it is an
answer probably unread, or put off to Later, and its transcript is where `locate`
says. `focus` is the prompt id of its newest such question.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.question_pages.write(pages, `*`, root=None, render=None)

Render each wanted session into `root` and remove every other page there.

The folder is replaced whole: a page whose questions have left the register does not
stay. A page whose transcript has not changed (size, time, focus) is not rendered
again, and a page whose text did not change is not rewritten, so the destination’s sync
has nothing to copy. Files are kept readable by their owner only. A transcript that
cannot be rendered is left out, and counted, never fatal. Returns `{"written":
[names], "removed": n, "failed": n}`; `written` is every page that exists.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)
