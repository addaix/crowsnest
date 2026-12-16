# crowsnest.mdlite

A small, safe markdown to HTML renderer for a session’s reply (#234).

A reply is markdown written by a model. The page shows it between the one-line gist and the
source, so it must read as formatted text and must never carry anything active. This module
does the least that does that, in one pass over *escaped* text:

- paragraphs, `#` headings (drawn as bold lines, never as page headings), bullet and
  numbered lists, fenced and indented code, block quotes, horizontal rules;
- `**bold**`, `*italic*`, ``code`` and `[text](https://...)` links (only `http` and
  `https` addresses become links; any other scheme stays as the text it was);
- everything else is text. Raw HTML in the reply is escaped, never passed through, and no
  attribute but `href` (with `rel` and `target` fixed) is ever written.

`render(text, *, clean=...)` takes a `clean` function applied to each line of the source
*before* it is escaped (the page’s sanitiser, so a credential-shaped string is withheld
before any markup is made around it). It is not a markdown implementation: a construct it
does not know is shown as the text it was. A fuller renderer (a library, or one in the
browser) can replace it behind the same one-argument seam.

### Functions

| [`render`](#crowsnest.mdlite.render)(text, \*[, clean])   | `text` (markdown) as a fragment of HTML that carries no script and no attribute   |
|------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|

### crowsnest.mdlite.render(text, `*`, clean=None)

`text` (markdown) as a fragment of HTML that carries no script and no attribute
: but a link’s `href`.
  <br/>
  `clean` is applied to every source line before it is escaped, and again to the line

with its markup marks (

```
``
```

\* \` 

```
``
```

) removed, so a credential-shaped string split by markup
is withheld too.

```pycon
>>> render("Use `ls -l`.\n\n- one\n- **two**")
'<p>Use <code>ls -l</code>.</p><ul><li>one</li><li><strong>two</strong></li></ul>'
>>> render("<script>alert(1)</script> [x](javascript:alert(1))")
'<p>&lt;script&gt;alert(1)&lt;/script&gt; [x](javascript:alert(1))</p>'
>>> render("[docs](https://example.org/a?b=1&c=2)")
'<p><a href="https://example.org/a?b=1&amp;c=2" rel="noopener noreferrer" target="_blank">docs</a></p>'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
