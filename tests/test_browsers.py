"""The browser the page tests run in stops a step that takes far more memory than a page needs."""

from __future__ import annotations

import pytest

#: Asks for 640 MB of script memory: 80 lists of 8 MB, and says how many it made.
FILL = "() => { const all = []; for (let i = 0; i < 80; i++) all.push(new Array(1e6).fill(i + 0.5)); return all.length; }"


def test_a_step_that_fills_a_pages_memory_is_stopped_and_the_browser_goes_on(browser):
    for step, stopped in ((FILL, True), ("() => 1 + 1", False)):
        context = browser.new_context()
        try:
            page = context.new_page()
            if stopped:
                with pytest.raises(Exception, match="crashed"):
                    page.evaluate(step)
            else:
                assert page.evaluate(step) == 2
        finally:
            context.close()
