"""A Check button per Owed row (#512): one ask with openloops' fixed check brief, from a
source of its own so the courier's gate can hold it, and nothing at all unless asked for.
"""

# ruff: noqa: F811  (the fixtures are imported by name, as pytest finds them)
from __future__ import annotations

import re

import pytest
from test_courier import (  # noqa: F401  (the fixtures are used by name)
    _accepting_home,
    _board,
    _session,
    _tell,
    fake_live,
    fake_recap,
    put,
    read,
    remote,
    run,
)
from test_owed import MADE, envelope

from crowsnest import config, report
from crowsnest.report import render_report

checks = pytest.importorskip("openloops.checks")


def page(**options):
    options = {"interactive": True, "owed": envelope(), **options}
    return render_report(
        {"sessions": [], "counts": {}}, made_at=MADE, tz="UTC", **options
    )


def buttons(html):
    return re.findall(r"<button[^>]*data-check[^>]*>Check</button>", html)


def test_no_button_unless_asked_for():
    assert buttons(page()) == []
    assert "owed-check" not in page().split("<script>")[0]


def test_a_static_page_has_no_button_even_when_asked_for():
    assert buttons(page(interactive=False, owed_check=True)) == []


def test_one_button_per_owed_row_with_the_fixed_brief_for_that_issue():
    got = buttons(page(owed_check=True))
    assert len(got) == 2  # the open rows of the fixture; the done one has none
    import html as _html

    first = next(b for b in got if "o/r#7" in _html.unescape(b))
    text = re.search(r'data-text="([^"]*)"', first).group(1)
    assert _html.unescape(text) == checks.check_brief("o/r#7")
    assert (
        f'data-source="{report.CHECK_SOURCE}"' in first and "data-console hidden" in first
    )
    # the title, which is data, is nowhere in what the button sends
    assert "secret" not in _html.unescape(text)


@pytest.mark.parametrize(
    "field,value",
    [
        ("number", "seven"),
        ("number", 7.9),
        ("number", True),
        ("number", 0),
        ("repo", "-R/x"),
        ("repo", "--force/x"),
        ("repo", "../.."),
        ("repo", "\u043e/r"),  # a Cyrillic look-alike
        ("url", "https://github.com/o/other/issues/7"),  # the link names another issue
    ],
)
def test_a_row_that_cannot_be_named_plainly_gets_no_button(field, value):
    env = envelope()
    env["rows"][0][field] = value
    assert len(buttons(page(owed=env, owed_check=True))) == 1  # the other open row


def test_a_done_row_gets_no_button():
    env = envelope()
    done = [r for r in env["rows"] if r["state"] == "discharged"]
    assert done and len(buttons(page(owed=env, owed_check=True))) == len(
        env["rows"]
    ) - len(done)


def test_the_source_is_not_the_pages_own():
    assert report.CHECK_SOURCE != "console"


def test_the_config_key_is_a_bool_and_off_by_default(tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text("[publish]\nowed = true\n")
    assert config.publish_settings(path=cfg).owed_check is False
    cfg.write_text("[publish]\nowed = true\nowed_check = true\n")
    assert config.publish_settings(path=cfg).owed_check is True
    cfg.write_text('[publish]\nowed_check = "yes"\n')
    with pytest.raises(ValueError, match="owed_check"):
        config.publish_settings(path=cfg)


def test_the_courier_holds_a_check_for_the_owners_tap_then_the_lookout_gets_it(
    remote, tmp_path
):
    """The held-ask path (#512): listed in ``approve_sources``, a check waits in
    Approvals and nothing is delivered until the page's approve."""
    brief = checks.check_brief("o/r#7")
    put(
        remote,
        "intents",
        "c1",
        {
            "kind": "ask",
            "session": report.CHECK_TARGET,
            "home": "",
            "text": brief,
            "status": "queued",
            "source": report.CHECK_SOURCE,
        },
    )
    find, sent, deliver = _board({"fixer": _session("fixer")})
    run(
        remote,
        tmp_path,
        find=find,
        deliver=deliver,
        approve_sources=(report.CHECK_SOURCE,),
    )
    held = read(remote, "intents", "c1")
    assert held["delivery"] == "approval" and sent == []
    assert held["text"] == brief  # the card shows exactly the fixed brief


def _with_checks():
    env = envelope()
    env["rows"][0].update(checked_at="2026-02-01T09:00:00+00:00", verdict="still-needed")
    env["rows"][1].update(checked_at="", verdict="")
    return env


def test_last_checked_shows_the_date_and_openloops_words_for_the_verdict():
    html = page(owed=_with_checks(), owed_check=True)
    assert "last checked 2026-02-01: still needed" in html
    assert html.count("never checked") == 1


def test_last_checked_is_off_without_the_flag_and_on_a_static_page():
    assert "last checked" not in page(owed=_with_checks())
    assert "last checked" not in page(
        owed=_with_checks(), owed_check=True, interactive=False
    )


def test_a_cache_without_the_fields_shows_nothing_and_an_unknown_verdict_is_not_drawn():
    assert "owed-checked" not in page(owed_check=True)
    env = envelope()
    env["rows"][0].update(
        checked_at="2026-02-01T09:00:00+00:00", verdict="<b>zzmarker</b>"
    )
    html = page(owed=env, owed_check=True)
    assert (
        "zzmarker" not in html
        and "last checked" not in html
        and "owed-checked" not in html
    )


def test_refresh_asks_openloops_for_checks_only_when_told_to(tmp_path):
    from crowsnest import owed

    seen = []

    def lister(**kw):
        seen.append(kw)
        return {"listed": True, "rows": []}

    owed.refresh(path=tmp_path / "a.json", lister=lister)
    owed.refresh(path=tmp_path / "b.json", lister=lister, checks=True)
    assert "checks" not in seen[0] and seen[1]["checks"] is True
