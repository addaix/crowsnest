"""A small, safe markdown to HTML renderer for a session's reply (#234).

A reply is markdown written by a model. The page shows it between the one-line gist and the
source, so it must read as formatted text and must never carry anything active. This module
does the least that does that, in one pass over *escaped* text:

- paragraphs, ``#`` headings (drawn as bold lines, never as page headings), bullet and
  numbered lists, fenced and indented code, block quotes, horizontal rules;
- ``**bold**``, ``*italic*``, ```code``` and ``[text](https://...)`` links (only ``http`` and
  ``https`` addresses become links; any other scheme stays as the text it was);
- everything else is text. Raw HTML in the reply is escaped, never passed through, and no
  attribute but ``href`` (with ``rel`` and ``target`` fixed) is ever written.

``render(text, *, clean=...)`` takes a ``clean`` function applied to each line of the source
*before* it is escaped (the page's sanitiser, so a credential-shaped string is withheld
before any markup is made around it). It is not a markdown implementation: a construct it
does not know is shown as the text it was. A fuller renderer (a library, or one in the
browser) can replace it behind the same one-argument seam.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable

__all__ = ["render"]

_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^\s{0,3}[-*+]\s+(.*)$")
_NUMBERED = re.compile(r"^\s{0,3}\d{1,3}[.)]\s+(.*)$")
_QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
_RULE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_INDENTED = re.compile(r"^( {4}|\t)(.*)$")

_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_ITALIC = re.compile(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])")
#: ``[text](address)`` as it reads *after* escaping: ``&`` is ``&amp;`` by then. Bounded, so
#: a line of brackets cannot make the match quadratic.
_LINK = re.compile(r"\[([^\[\]\n]{1,500})\]\((https?://[^\s)<>\"']{1,2000})\)")
#: What markup removes from a line before the sanitiser reads it again (see ``_withheld``).
_MARKUP = re.compile(r"[*`]")


def _emphasis(text: str) -> str:
    return _ITALIC.sub(r"<em>\1</em>", _BOLD.sub(r"<strong>\1</strong>", text))


def _inline(escaped: str) -> str:
    """Inline markup over text that is already escaped: code first (its content is left
    alone), then links and emphasis in what is between."""
    out, last = [], 0
    for found in _CODE.finditer(escaped):
        out.append(_marks(escaped[last : found.start()]))
        out.append(f"<code>{found.group(1)}</code>")
        last = found.end()
    out.append(_marks(escaped[last:]))
    return "".join(out)


def _marks(text: str) -> str:
    """Links, then emphasis, in text with no code span. A link becomes a placeholder
    first, so emphasis marks inside its address cannot reach its attribute, and its text
    takes emphasis of its own."""
    links: list[str] = []

    def keep(m: re.Match) -> str:
        links.append(
            f'<a href="{m.group(2)}" rel="noopener noreferrer" target="_blank">'
            f"{_emphasis(m.group(1))}</a>"
        )
        return f"\x00{len(links) - 1}\x00"

    text = _emphasis(_LINK.sub(keep, text))
    return re.sub(r"\x00(\d+)\x00", lambda m: links[int(m.group(1))], text)


def _withheld(line: str, clean: Callable[[str], str] | None) -> str:
    """``line`` cleaned twice: as written, and with its markup marks taken out, because
    ``ghp_**AAAA**AAAA`` is no credential until the marks are gone and is one on the page.
    When the second reading changes anything, the marks-free reading is what is kept."""
    if clean is None:
        return line
    line = clean(line)
    bare = _MARKUP.sub("", line)
    cleaned = clean(bare)
    return line if cleaned == bare else cleaned


def render(text: str, *, clean: Callable[[str], str] | None = None) -> str:
    """``text`` (markdown) as a fragment of HTML that carries no script and no attribute
        but a link's ``href``.

        ``clean`` is applied to every source line before it is escaped, and again to the line
    with its markup marks (``* ` ``) removed, so a credential-shaped string split by markup
    is withheld too.

        >>> render("Use `ls -l`.\\n\\n- one\\n- **two**")
        '<p>Use <code>ls -l</code>.</p><ul><li>one</li><li><strong>two</strong></li></ul>'
        >>> render("<script>alert(1)</script> [x](javascript:alert(1))")
        '<p>&lt;script&gt;alert(1)&lt;/script&gt; [x](javascript:alert(1))</p>'
        >>> render("[docs](https://example.org/a?b=1&c=2)")
        '<p><a href="https://example.org/a?b=1&amp;c=2" rel="noopener noreferrer" target="_blank">docs</a></p>'
    """
    text = str(text or "").replace("\x00", "")
    lines = [_withheld(line, clean) for line in text.splitlines()]
    esc = [html.escape(line, quote=True) for line in lines]
    blocks: list[str] = []
    paragraph: list[str] = []
    i = 0

    def flush() -> None:
        if paragraph:
            blocks.append("<p>" + "<br>".join(_inline(p) for p in paragraph) + "</p>")
            paragraph.clear()

    while i < len(lines):
        line, shown = lines[i], esc[i]
        if not line.strip():
            flush()
            i += 1
        elif _FENCE.match(line):
            flush()
            fence, body = _FENCE.match(line).group(1), []
            i += 1
            while i < len(lines) and not lines[i].lstrip().startswith(fence):
                body.append(esc[i])
                i += 1
            i += 1  # the closing fence, or the end of the text
            blocks.append("<pre><code>" + "\n".join(body) + "</code></pre>")
        elif _HEADING.match(line):
            flush()
            heading = html.escape(_HEADING.match(line).group(1), quote=True)
            blocks.append(f"<p><strong>{_inline(heading)}</strong></p>")
            i += 1
        elif _RULE.match(line):
            flush()
            blocks.append("<hr>")
            i += 1
        elif _BULLET.match(line) or _NUMBERED.match(line):
            flush()
            tag, item = ("ul", _BULLET) if _BULLET.match(line) else ("ol", _NUMBERED)
            items = []
            while i < len(lines) and item.match(lines[i]):
                items.append(
                    _inline(html.escape(item.match(lines[i]).group(1), quote=True))
                )
                i += 1
            blocks.append(
                f"<{tag}>" + "".join(f"<li>{x}</li>" for x in items) + f"</{tag}>"
            )
        elif _QUOTE.match(line):
            flush()
            quoted = []
            while i < len(lines) and _QUOTE.match(lines[i]):
                quoted.append(
                    _inline(html.escape(_QUOTE.match(lines[i]).group(1), quote=True))
                )
                i += 1
            blocks.append("<blockquote><p>" + "<br>".join(quoted) + "</p></blockquote>")
        elif _INDENTED.match(line) and not paragraph:
            body = []
            while i < len(lines) and (_INDENTED.match(lines[i]) or not lines[i].strip()):
                body.append(html.escape(_INDENTED.sub(r"\2", lines[i]), quote=True))
                i += 1
            blocks.append("<pre><code>" + "\n".join(body).rstrip() + "</code></pre>")
        else:
            paragraph.append(shown)
            i += 1
    flush()
    return "".join(blocks)
