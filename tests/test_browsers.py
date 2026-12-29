"""The browser the page tests run in stops a step that takes far more memory than a page needs."""

from __future__ import annotations

import pytest

#: Fills script memory with 80 lists of 4 MB or more, and says how many it made.
FILL = "() => { const all = []; for (let i = 0; i < 80; i++) all.push(new Array(1e6).fill(i + 0.5)); return all.length; }"


def test_a_step_that_fills_the_pages_memory_is_stopped(browser):
    context = browser.new_context()
    try:
        page = context.new_page()
        with pytest.raises(Exception, match="crashed"):
            page.evaluate(FILL)
    finally:
        context.close()


def test_the_browser_goes_on_after_a_page_was_stopped(browser):
    context = browser.new_context()
    try:
        assert context.new_page().evaluate("() => 1 + 1") == 2
    finally:
        context.close()
