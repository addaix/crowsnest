"""The small markdown renderer for a reply (#234): formatted text, never anything active."""

from __future__ import annotations

import re

import pytest

from crowsnest.mdlite import render


def test_paragraphs_lists_code_and_emphasis_are_drawn():
    html = render(
        "Intro with `code` and **bold** and *em*.\n\n"
        "1. first\n2. second\n\n- a\n- b\n\n```\nls -l\nrm x\n```\n\n> quoted"
    )
    assert (
        "<p>Intro with <code>code</code> and <strong>bold</strong> and <em>em</em>.</p>"
        in html
    )
    assert "<ol><li>first</li><li>second</li></ol>" in html
    assert "<ul><li>a</li><li>b</li></ul>" in html
    assert "<pre><code>ls -l\nrm x</code></pre>" in html
    assert "<blockquote><p>quoted</p></blockquote>" in html


def test_a_heading_is_a_bold_line_never_a_page_heading():
    html = render("## Result\n\nIt works.")
    assert "<strong>Result</strong>" in html and "<h2" not in html


@pytest.mark.parametrize(
    "hostile",
    [
        "<script>alert(1)</script>",
        '<img src=x onerror="alert(1)">',
        "[x](javascript:alert(1))",
        "[x](data:text/html;base64,AAAA)",
        '[x](https://example.org/"onmouseover="alert(1))',
        "<a href='https://e.org'>x</a>",
        "```\n</code></pre><script>alert(1)</script>\n```",
    ],
)
def test_nothing_active_survives(hostile):
    html = render(hostile)
    assert "<script" not in html and "<img" not in html
    # the only tag that takes an attribute is a link, and it takes href, rel and target
    for tag in re.findall(r"<(\w+)([^>]*)>", html):
        name, attrs = tag
        if attrs.strip():
            assert name == "a", html
            assert set(re.findall(r'(\w+)="', attrs)) <= {"href", "rel", "target"}, html
    assert "onerror=" not in html.replace("&quot;", "") or "&lt;img" in html


def test_only_web_addresses_become_links():
    html = render("[ok](https://example.org/a?b=1&c=2) [no](ftp://example.org)")
    assert 'href="https://example.org/a?b=1&amp;c=2"' in html
    assert html.count("<a ") == 1


def test_the_cleaner_runs_before_anything_is_made_of_a_line():
    html = render(
        "token ghp_SECRET here\n\nplain",
        clean=lambda s: s.replace("ghp_SECRET", "[withheld]"),
    )
    assert "ghp_SECRET" not in html and "[withheld]" in html


def test_empty_text_is_empty():
    assert render("") == "" and render(None) == ""


def clean_page(line):
    from crowsnest.live import publishable

    return publishable(line)


@pytest.mark.parametrize(
    "split",
    ["ghp_**" + "A" * 18 + "**" + "A" * 18, "ghp_`" + "A" * 18 + "`" + "A" * 18],
)
def test_a_credential_split_by_markup_is_withheld(split):
    html = render(f"token {split} here", clean=clean_page)
    assert "AAAAAAAAAAAAAAAAAA" not in html and "withheld" in html


def test_a_code_blocks_indentation_survives_the_page_cleaner():
    html = render("```python\ndef f():\n    return 1\n```", clean=clean_page)
    assert "    return 1" in html


def test_emphasis_marks_in_an_address_do_not_reach_the_attribute_and_nest_cleanly():
    html = render("[x](https://e.org/**) and **y**")
    assert 'href="https://e.org/**"' in html and "<strong>y</strong>" in html
    assert render("[**bold** link](https://e.org/a)").count("<strong>") == 1


def test_a_line_of_brackets_is_not_quadratic():
    import time

    start = time.perf_counter()
    render("[" * 20000)
    assert time.perf_counter() - start < 1.0
