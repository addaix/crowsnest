"""The browser the page tests run in, wherever there is one.

A test that takes the ``browser`` fixture (``conftest.py``) runs in headless Chromium
through Playwright, the ``browser`` extra:

    uv pip install -e '.[dev,browser]' && playwright install chromium
    pytest -m browser

Without them those tests are skipped, one by one: the other tests of the same file still
run. Where :data:`REQUIRED` is set (to anything but ``0``), as in the CI job that is there
for them, a missing browser is a failure instead, so that job can never pass by running
nothing. So is whatever else a test needs of the machine (:func:`missing`): a finger that
scrolls, a phone-like font.
"""

from __future__ import annotations

import os
from contextlib import contextmanager

import pytest

#: The environment variable that says a missing browser is a failure.
REQUIRED = "CROWSNEST_BROWSER_TESTS"

#: How the test browser starts. A page here needs well under 100 MB of script memory; a
#: step that hands a live object back to the test (``() => cy.zoom(2)`` answers with the
#: whole map) makes Playwright copy all it reaches, 3 GB and more. The limit stops that
#: step at once, as "Target crashed": put its body in braces, so that it returns nothing.
LAUNCH_ARGS = ("--mute-audio", "--js-flags=--max-old-space-size=256")

try:
    from playwright.sync_api import expect
except ImportError:

    def expect(*args, **kwargs):
        """Never reached: a test that expects something of a page has a ``browser``."""
        raise RuntimeError("Playwright is not installed")

    expect.set_options = lambda **options: None


def missing(why: str):
    """Skip the test, or fail it where a browser is required."""
    if os.environ.get(REQUIRED, "0") not in ("", "0"):
        pytest.fail(f"{REQUIRED} is set, and here {why}", pytrace=False)
    pytest.skip(why)


@contextmanager
def chromium():
    """A headless Chromium, or the reason there is none (:func:`missing`)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        missing("Playwright is not installed")
    with sync_playwright() as play:
        try:
            found = play.chromium.launch(args=list(LAUNCH_ARGS))
        except Exception as exc:  # noqa: BLE001 -- not installed, or it cannot start here
            missing(f"Playwright has no Chromium: {exc}")
        try:
            yield found
        finally:
            found.close()
