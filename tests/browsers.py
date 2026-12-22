"""The browser the page tests run in, wherever there is one.

A test that takes the ``browser`` fixture (``conftest.py``) runs in headless Chromium
through Playwright, the ``browser`` extra:

    uv pip install -e '.[dev,browser]' && playwright install chromium
    pytest -m browser

Without them those tests are skipped, one by one: the other tests of the same file still
run. Where :data:`REQUIRED` is set, as in the CI job that is there for them, a missing
browser is a failure instead, so that job can never pass by running nothing.
"""

from __future__ import annotations

import os
from contextlib import contextmanager

import pytest

#: The environment variable that says a missing browser is a failure.
REQUIRED = "CROWSNEST_BROWSER_TESTS"

try:
    from playwright.sync_api import expect
except ImportError:

    def expect(*args, **kwargs):
        """Never reached: a test that expects something of a page has a ``browser``."""
        raise RuntimeError("Playwright is not installed")

    expect.set_options = lambda **options: None


def _missing(why: str):
    """Skip the test, or fail it where a browser is required."""
    if os.environ.get(REQUIRED):
        pytest.fail(f"{REQUIRED} is set and there is no browser: {why}", pytrace=False)
    pytest.skip(why)


@contextmanager
def chromium():
    """A headless Chromium, or the reason there is none (:func:`_missing`)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        _missing("Playwright is not installed")
    with sync_playwright() as play:
        try:
            found = play.chromium.launch(args=["--mute-audio"])
        except Exception as exc:  # noqa: BLE001 -- not installed, or it cannot start here
            _missing(f"no Chromium for Playwright here: {exc}")
        try:
            yield found
        finally:
            found.close()
