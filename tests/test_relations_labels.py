"""Labels on inbox items: archive, save and label an ask or an answer, never delete it.

Three layers. The record: a labels entry in an attention document's ``ext`` survives the
import whichever copy wins (:mod:`crowsnest.labels`, :func:`crowsnest.attention.import_docs`).
The page's data: what the snapshot carries of a labelled item. The page itself, in a real
browser with touch emulation and real touch gestures (through the DevTools protocol): a
partial swipe shows the choices, a full swipe archives, every action is also in the row's
menu, and a label is written to the owner's record. The browser tests are skipped where
Playwright or its Chromium is not installed.
"""

from __future__ import annotations

import itertools
import json
import re
import uuid

import pytest

from crowsnest import attention, labels
from crowsnest import relations as R
from crowsnest.relations_page import (
    LABELS_LIBRARY,
    TOAST_LIBRARY,
    inbox_answers,
    render_relations_page,
)

ITEM = [str(uuid.UUID(int=n)) for n in range(1, 9)]  # item ids, as the record has them
T1, T2, T3 = "2026-01-01T10:00:00Z", "2026-01-01T11:00:00Z", "2026-01-01T12:00:00Z"


def entry(ids, *, rev="r1", at=T2):
    return {"ids": list(ids), "rev": rev, "at": at}


def record(item, *, updated_at=T1, **ext):
    """An attention document as a page or a verb writes it."""
    doc = {"id": item, "updated_at": updated_at}
    if ext:
        doc["ext"] = ext
    return doc


# ---------------------------------------------------------------------------------------
# the record


def test_a_hiding_label_lapses_when_the_item_changes_and_the_others_stay():
    held = entry(["archive/done", "saved/pinned", "copied", "deleted"])
    assert labels.effective(held, rev="r1") == held["ids"]
    assert labels.effective(held, rev="r2") == ["saved/pinned", "copied"]
    assert labels.hidden(["archive"]) and labels.hidden(["deleted"])
    assert not labels.hidden(["saved", "wait-for-bob"])
    assert labels.gone(["archive", "deleted"]) and not labels.gone(["archive"])


def test_an_entry_a_page_wrote_is_read_as_input():
    doc = record(
        ITEM[0], labels={"ids": ["saved", "Not An Id", 7, "a/b/c", "saved"], "at": 3}
    )
    assert labels.read_entry(doc) == {"ids": ["saved"], "rev": "", "at": ""}
    assert labels.read_entry(record(ITEM[0], session_id="s")) is None
    assert labels.read_entry({"ext": {"labels": "archive"}}) is None
    too_many = [f"l{i}" for i in range(labels.MAX_LABELS + 5)]
    assert (
        len(labels.read_entry(record(ITEM[0], labels=entry(too_many)))["ids"])
        == labels.MAX_LABELS
    )


def test_the_scheme_is_one_the_label_component_accepts():
    families = labels.SCHEME["families"]
    assert [f["id"] for f in families] == ["archive", "saved"]
    assert {f["side"] for f in families} == {"leading", "trailing"}
    for family in families:
        assert all(labels.head(d["id"]) == family["id"] for d in family["labels"])
        assert labels.is_label_id(family["id"])
    assert labels.hiding() == {"archive"}


def test_labels_set_on_a_page_survive_an_import_that_keeps_the_local_record():
    """The record here is newer (a verb ran), the mirror's copy carries a label: both stay."""
    store = {ITEM[0]: record(ITEM[0], updated_at=T3, session_id="s1")}
    mirror = record(ITEM[0], updated_at=T1, labels=entry(["archive"]))
    assert attention.import_docs([mirror], store=store)["kept"] == 1
    assert store[ITEM[0]]["updated_at"] == T3
    assert store[ITEM[0]]["ext"] == {"session_id": "s1", "labels": entry(["archive"])}


def test_labels_here_survive_an_import_of_a_newer_record_that_lacks_them():
    """A page that knew nothing of labels wrote the document whole: the labels are kept."""
    store = {ITEM[0]: record(ITEM[0], updated_at=T1, labels=entry(["saved"]))}
    newer = record(ITEM[0], updated_at=T3, session_id="s1")
    assert attention.import_docs([newer], store=store)["written"] == 1
    assert store[ITEM[0]]["ext"] == {"session_id": "s1", "labels": entry(["saved"])}


def test_the_newer_labels_entry_wins_whichever_document_wins():
    older, newer = entry(["archive"], at=T1), entry([], at=T3)
    store = {ITEM[0]: record(ITEM[0], updated_at=T3, labels=older)}
    attention.import_docs([record(ITEM[0], updated_at=T1, labels=newer)], store=store)
    assert store[ITEM[0]]["ext"]["labels"] == newer  # cleared elsewhere, later
    store = {ITEM[1]: record(ITEM[1], updated_at=T1, labels=newer)}
    attention.import_docs([record(ITEM[1], updated_at=T3, labels=older)], store=store)
    assert store[ITEM[1]]["ext"]["labels"] == newer


def test_a_document_a_page_made_for_a_label_alone_is_a_record():
    """The page creates the document when the item had none: an id, a time, the labels."""
    store: dict = {}
    made = record(ITEM[2], updated_at="2026-01-01T10:00:00.123Z", labels=entry(["saved"]))
    assert attention.import_docs([made], store=store)["written"] == 1
    assert labels.of_items([ITEM[2], ITEM[3], "not-an-id"], store=store) == {
        ITEM[2]: entry(["saved"])
    }


# ---------------------------------------------------------------------------------------
# the page's data


def question(i, **more):
    return {
        "question": f"question {i}?",
        "answer": f"answer {i}.",
        "state": "answered",
        "label": f"session-{i}",
        "session_id": f"s{i}",
        "session_url": f"https://claude.ai/code/session_{i}",
        "asked_at": f"2026-01-01T0{i}:00:00Z",
        "answered_at": f"2026-01-01T0{i}:30:00Z",
        "unread": True,
        "item": ITEM[i],
        "rev": f"r{i}",
        **more,
    }


def test_an_archived_answer_leaves_the_unread_list_and_stays_on_the_page():
    asked = [question(i) for i in range(1, 5)] + [question(5, unread=False)]
    marks = {
        ITEM[2]: entry(["archive/done"], rev="r2"),
        ITEM[3]: entry(["archive"], rev="an-older-answer"),  # the answer changed since
        ITEM[5]: entry(["saved/pinned"], rev="r5"),
        ITEM[4]: entry(["deleted", "archive"], rev="r4"),
    }
    found = inbox_answers(asked, labels=marks)
    assert found["unread"] == 2  # 1 and 3: 2 is archived, 4 deleted, 5 read
    rows = {row["id"]: row for row in found["rows"]}
    assert set(rows) == {
        ITEM[1],
        ITEM[2],
        ITEM[3],
        ITEM[5],
    }  # the deleted one is not carried
    assert rows[ITEM[2]]["labels"] == ["archive/done"]
    assert rows[ITEM[3]]["labels"] == [] and rows[ITEM[3]]["labelled"] == T2
    assert rows[ITEM[5]]["labels"] == ["saved/pinned"] and rows[ITEM[5]]["read"] is True
    assert "labels" not in rows[ITEM[1]]


def _config(html):
    found = re.search(
        r'<script type="application/json" id="relations-config">(.*?)</script>',
        html,
        re.DOTALL,
    )
    return json.loads(found.group(1))


def test_the_page_carries_the_scheme_the_asks_and_both_libraries():
    doc = R.relations(_rows(), as_of="2026-01-01T12:00:00+00:00")
    asks = {
        "session:s0": {"item": ITEM[0], "rev": "r0", "ids": ["saved", "No"], "at": T2}
    }
    html = render_relations_page(doc, asks=asks, reference="crowsnest item")
    config = _config(html)["labels"]
    assert config["scheme"] == labels.SCHEME
    assert config["asks"] == {
        "session:s0": {"item": ITEM[0], "rev": "r0", "ids": ["saved"], "at": T2}
    }
    assert config["reference"] == "crowsnest item"
    assert "ZodalLabelledRows" in html and "UndoToast" in html


@pytest.mark.parametrize("name", [LABELS_LIBRARY, TOAST_LIBRARY, "undo-toast.css"])
def test_a_vendored_file_can_sit_inside_the_page(name):
    """Inlined in a ``<script>`` or ``<style>`` element: nothing in it may close one."""
    from crowsnest.relations_page import _DATA

    text = (_DATA / name).read_text(encoding="utf-8").lower()
    assert "</script" not in text and "</style" not in text and "<!--" not in text


def test_the_item_command_prints_what_a_reference_points_to(monkeypatch):
    from crowsnest import __main__ as cli
    from crowsnest import tools

    found = {
        "kind": "answer",
        "item": ITEM[1],
        "rev": "r1",
        "session": "parser",
        "session_id": "s1",
        "question": "Why so slow?",
        "answer": "A low priority.",
        "state": "answered",
        "asked_at": "2026-01-01T10:00:00Z",
        "answered_at": "2026-01-01T10:30:00Z",
        "url": "https://claude.ai/code/session_1",
        "labels": ["archive/done"],
    }
    monkeypatch.setattr(tools, "item", lambda item_id, **_: found)
    out = cli.item(ITEM[1])
    assert out.startswith(f"answer {ITEM[1]}\nsession: parser\n")
    assert "Question:\nWhy so slow?" in out and "Answer:\nA low priority." in out
    assert (
        "labels: archive/done" in out and "open: https://claude.ai/code/session_1" in out
    )
    assert json.loads(cli.item(ITEM[1], json=True)) == found

    def missing(item_id, **_):
        raise KeyError(f"no inbox item has the id {item_id!r}")

    monkeypatch.setattr(tools, "item", missing)
    with pytest.raises(SystemExit, match="no inbox item"):
        cli.item("0" * 8)


# ---------------------------------------------------------------------------------------
# the page, in a browser

PHONE = {"width": 390, "height": 844}
DESK = {"width": 1280, "height": 800}
ORIGIN = "http://crowsnest.test"
STORE = "/api/crowsnest"
TARGET = 44  # the least a thumb can hit, in CSS pixels


def _rows():
    return [
        {
            "session_id": f"s{i}",
            "label": f"session-{i}",
            "status": "idle",
            "cwd": f"/w/place{i % 3}",
            "project": f"place{i % 3}",
            "session_url": f"https://claude.ai/code/session_{i}",
            "verdict": {
                "group": "needs_you",
                "why": "decision",
                "reason": f"choose between the two ways of doing thing {i}",
                "said_at": "2026-01-01T11:00:00+00:00",
            }
            if i < 4
            else {"group": "working", "reason": "Bash"},
        }
        for i in range(6)
    ]


def _asks(marks=None):
    """What the snapshot says of each session's ask: item ``ITEM[i]`` for session ``i``."""
    out = {f"session:s{i}": {"item": ITEM[i], "rev": f"r{i}"} for i in range(6)}
    for i, held in (marks or {}).items():
        out[f"session:s{i}"].update(ids=held["ids"], at=held["at"])
    return out


class FakeStore:
    """The console store's attention documents, in memory, and what the page wrote."""

    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.status = 200
        self.puts: list[tuple[str, dict]] = []

    def handle(self, route):
        request = route.request
        path = re.sub(r"^https?://[^/]+", "", request.url).split("?")[0]
        found = re.fullmatch(re.escape(STORE) + r"/docs/attention/([0-9a-f-]{36})", path)
        if not found:
            return route.fulfill(status=404, body="")
        if self.status != 200:
            return route.fulfill(status=self.status, body="")
        item = found.group(1)
        if request.method == "PUT":
            self.docs[item] = json.loads(request.post_data or "{}")
            self.puts.append((item, self.docs[item]))
            return route.fulfill(
                status=200, content_type="application/json", body=json.dumps({"id": item})
            )
        if item not in self.docs:
            return route.fulfill(status=404, body="")
        body = json.dumps({"id": item, "data": self.docs[item]})
        return route.fulfill(status=200, content_type="application/json", body=body)


#: Run before the page's own script: record what it would open or copy instead of doing it.
#: A click in a test must never reach a real site or the machine's clipboard.
SEAMS = """
window.__opened = [];
window.open = (...args) => { window.__opened.push(args); return null; };
window.__copied = [];
Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {
  writeText: (text) => { window.__copied.push(text); return Promise.resolve(); } } });
"""

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect
expect.set_options(timeout=20_000)  # a loaded machine answers late


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as play:
        try:
            found = play.chromium.launch(args=["--mute-audio"])
        except Exception as exc:  # noqa: BLE001 -- no browser on this machine
            pytest.skip(f"no Chromium for Playwright here: {exc}")
        yield found
        found.close()


@pytest.fixture
def served(browser):
    """``open(fragment, marks=, answers=, console=, touch=)`` gives a page on the inbox's asks;
    ``.store`` is its console store. Every page of one test shares one browser profile, so
    what one keeps in the browser the next one finds."""
    store = FakeStore()
    contexts: dict[bool, object] = {}
    pages = []

    def open_(
        fragment="#lens=inbox&box=asks",
        *,
        marks=None,
        answers=None,
        console=STORE,
        touch=True,
    ):
        if answers is None:  # one unread answer, so the inbox has its two lanes
            answers = inbox_answers([question(6)])
        if touch not in contexts:
            contexts[touch] = browser.new_context(
                viewport=PHONE if touch else DESK,
                device_scale_factor=2 if touch else 1,
                is_mobile=touch,
                has_touch=touch,
            )
            contexts[touch].add_init_script(SEAMS)
        html = render_relations_page(
            R.relations(_rows(), as_of="2026-01-01T12:00:00+00:00"),
            entry="inbox",
            console=console,
            answers=answers,
            asks=_asks(marks),
            reference="crowsnest item",
        )
        page = contexts[touch].new_page()
        page.errors = []
        page.on("pageerror", lambda exc: page.errors.append(str(exc)))
        page.route(
            ORIGIN + "/",
            lambda route: route.fulfill(status=200, content_type="text/html", body=html),
        )
        page.route(ORIGIN + "/api/**", store.handle)
        page.goto(ORIGIN + "/" + fragment)
        expect(page.locator("#lenses .pick").first).to_be_visible()
        pages.append(page)
        return page

    open_.store = store
    yield open_
    for page in pages:
        assert page.errors == [], page.errors
    for context in contexts.values():
        context.close()


def row(page, i):
    return page.locator(f'#inbox [data-labelled-id="{ITEM[i]}"]')


def drag(page, locator, *, by, lift=True):
    """One finger down in the middle of ``locator``, dragged ``by`` pixels sideways (left
    is negative) slowly enough that speed decides nothing, then lifted."""
    box = locator.bounding_box()
    x = box["x"] + (box["width"] - 30 if by < 0 else 30)
    y = box["y"] + box["height"] / 2
    cdp = page.context.new_cdp_session(page)

    def touch(kind, at):
        points = [] if kind == "touchEnd" else [{"x": at, "y": y}]
        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})

    touch("touchStart", x)
    steps = 10
    for step in range(1, steps + 1):
        touch("touchMove", x + by * step / steps)
        page.wait_for_timeout(30)
    page.wait_for_timeout(120)  # at rest before the lift: a fling is not what is tested
    if lift:
        touch("touchEnd", x)
        page.wait_for_timeout(300)
    return lambda: (touch("touchEnd", x), page.wait_for_timeout(300))


def chips(page):
    """The inbox's filter chips as words: each one's name, then its count when it has one."""
    return page.evaluate(
        "() => [...document.querySelectorAll('#boxes .pick')].map((b) => {"
        " const n = b.querySelector('.n');"
        " return b.firstChild.textContent + (n ? ' ' + n.textContent : ''); })"
    )


def wrote(page, store, i, ids):
    """Wait until the labels the record holds for session ``i``'s ask are ``ids``."""
    for _ in range(50):
        entry_ = ((store.docs.get(ITEM[i]) or {}).get("ext") or {}).get("labels")
        if entry_ and entry_["ids"] == ids:
            return entry_
        page.wait_for_timeout(100)
    raise AssertionError(f"the record holds {store.docs.get(ITEM[i])}, not {ids}")


def test_each_item_is_a_card_with_a_menu_a_thumb_can_hit(served):
    page = served()
    cards = page.locator("#inbox .item")
    assert cards.count() >= 4
    tops = [cards.nth(i).bounding_box() for i in range(3)]
    for above, below in itertools.pairwise(tops):
        assert below["y"] - (above["y"] + above["height"]) >= 6  # a gap, not a hairline
    more = row(page, 0).locator(".zodal-row-more")
    box = more.bounding_box()
    assert box["width"] >= TARGET and box["height"] >= TARGET
    # named by what the row says: two asks of one session never share a name
    assert (
        more.get_attribute("aria-label")
        == "Actions for choose between the two ways of doing thing 0"
    )
    # nothing of the swipe is reachable until the row is open
    assert row(page, 0).locator(".zodal-swipe-actions:not([inert])").count() == 0


def test_a_partial_swipe_shows_the_choices_and_a_tap_takes_one(served):
    page = served()
    drag(page, row(page, 0), by=-170)
    assert row(page, 0).get_attribute("data-open") == "trailing"
    shown = row(page, 0).locator(
        '.zodal-swipe-actions[data-side="trailing"] .zodal-swipe-action'
    )
    assert shown.all_inner_texts() == ["More", "Done", "Archive"]
    assert ITEM[0] not in served.store.docs  # showing the choices changes nothing
    shown.nth(1).tap()
    expect(row(page, 0)).to_have_count(0)
    assert chips(page) == ["All", "Asks 3", "Answers 1", "Archived 1"]
    assert wrote(page, served.store, 0, ["archive/done"])["rev"] == "r0"
    # the other side: keep it close
    drag(page, row(page, 1), by=170)
    assert row(page, 1).get_attribute("data-open") == "leading"
    row(page, 1).locator('[data-action="apply:saved/pinned"]').tap()
    expect(row(page, 1).locator(".zodal-label-chip")).to_have_text("Saved · Pinned")
    assert (
        page.locator("#inbox [data-labelled-id]").first.get_attribute("data-labelled-id")
        == ITEM[1]
    )


def test_a_full_swipe_archives_on_release_and_undo_brings_it_back(served):
    page = served()
    lift = drag(page, row(page, 2), by=-330, lift=False)
    assert row(page, 2).get_attribute("data-armed") == "trailing"
    assert ITEM[2] not in served.store.docs  # nothing happens before the finger lifts
    lift()
    expect(row(page, 2)).to_have_count(0)
    toast = page.locator(".undo-toast")
    expect(toast).to_contain_text("Archived")
    wrote(page, served.store, 2, ["archive"])
    toast.get_by_role("button", name="Undo").tap()
    expect(row(page, 2)).to_have_count(1)
    expect(page.locator("#boxes .pick", has_text="Archived")).to_have_count(0)
    wrote(page, served.store, 2, [])


def test_a_vertical_drag_scrolls_and_never_labels(served):
    page = served("#lens=inbox&box=asks")
    box = row(page, 0).bounding_box()
    cdp = page.context.new_cdp_session(page)
    cdp.send(
        "Input.synthesizeScrollGesture",
        {
            "x": box["x"] + 100,
            "y": box["y"] + 20,
            "yDistance": -200,
            "xDistance": -30,
            "gestureSourceType": "touch",
            "speed": 800,
        },
    )
    page.wait_for_timeout(300)
    assert page.locator("#inbox [data-open]").count() == 0
    assert served.store.puts == []


def test_the_menu_holds_every_action_and_the_record_keeps_what_it_had(served):
    served.store.docs[ITEM[0]] = {
        "id": ITEM[0],
        "updated_at": T1,
        "seen_rev": "r0",
        "ext": {"session_id": "s0"},
    }
    page = served()
    row(page, 0).locator(".zodal-row-more").tap()
    sheet = page.locator("dialog.zodal-sheet[open]")
    expect(sheet).to_be_visible()
    names = [
        re.sub(r"\s+", " ", t).strip()
        for t in sheet.locator(".zodal-sheet-item").all_inner_texts()
    ]
    assert names[:3] == [
        "Copy text",
        "Copy reference Where an agent finds it",
        "Open the session",
    ]
    for label in (
        "Archive",
        "Done",
        "Stale",
        "Filed",
        "Noise",
        "Save",
        "Pinned",
        "Follow up",
    ):
        assert any(name.startswith(label) for name in names), label
    assert not any(
        name.startswith("Delete") for name in names
    )  # only what is archived can go
    assert not any(
        name.startswith("Copied") for name in names
    )  # a mark the page sets, not a choice
    assert names[-1] == "New label…" and sheet.locator("input").count() == 0
    expect(sheet.locator(".zodal-sheet-title")).to_have_text(
        "choose between the two ways of doing thing 0"
    )
    expect(sheet.locator(".zodal-sheet-subtitle")).to_have_text("session-0")
    sheet.locator('[data-label="archive/stale"]').tap()
    expect(sheet).to_have_count(0)
    expect(row(page, 0)).to_have_count(0)
    wrote(page, served.store, 0, ["archive/stale"])
    stored = served.store.docs[ITEM[0]]
    assert stored["seen_rev"] == "r0" and stored["updated_at"] == T1
    assert stored["ext"]["session_id"] == "s0"


def test_a_label_of_ones_own_gets_a_chip_and_a_filter(served):
    page = served()
    row(page, 1).locator(".zodal-row-more").tap()
    page.locator("dialog.zodal-sheet [data-new]").tap()
    field = page.locator("dialog.zodal-sheet input")
    expect(field).to_be_focused()
    field.fill("Wait for Bob")
    field.press("Enter")
    expect(row(page, 1).locator(".zodal-label-chip")).to_have_text("Wait for bob")
    assert chips(page) == ["All", "Asks 4", "Answers 1", "Wait for bob 1"]
    page.locator("#boxes .pick", has_text="Wait for bob").tap()
    assert page.locator("#inbox [data-labelled-id]").count() == 1
    assert "box=wait-for-bob" in page.url
    assert (
        page.locator(".undo-toast").count() == 0
    )  # the row stayed: its chip is the feedback


def test_copy_gives_the_text_or_a_reference_an_agent_can_follow(served):
    page = served()
    row(page, 0).locator(".zodal-row-more").tap()
    page.locator('dialog.zodal-sheet [data-action="copy-ref"]').tap()
    expect(row(page, 0).locator(".zodal-label-chip")).to_have_text("Copied")
    expect(page.locator("dialog.zodal-sheet")).to_have_count(0)
    reference = page.evaluate("window.__copied")[-1].split("\n")
    assert reference[0].startswith('Ask from the Claude Code session "session-0"')
    assert "choose between the two ways of doing thing 0" in reference[0]
    assert reference[1] == "Session: https://claude.ai/code/session_0"
    assert reference[2] == f"Full text: crowsnest item {ITEM[0]}"
    row(page, 0).locator(".zodal-row-more").tap()
    page.locator('dialog.zodal-sheet [data-action="copy-text"]').tap()
    expect(page.locator("dialog.zodal-sheet")).to_have_count(0)
    text = page.evaluate("window.__copied")[-1]
    assert text == "session-0 asks: choose between the two ways of doing thing 0"
    wrote(page, served.store, 0, ["copied"])
    row(page, 0).locator(".zodal-row-more").tap()
    page.locator('dialog.zodal-sheet [data-action="open"]').tap()
    assert page.evaluate("window.__opened")[0][0] == "https://claude.ai/code/session_0"


def test_what_the_snapshot_says_is_drawn_and_archived_items_have_their_own_list(served):
    answers = inbox_answers(
        [question(6), question(7)], labels={ITEM[7]: entry(["archive/filed"], rev="r7")}
    )
    marks = {3: entry(["saved/pinned"]), 0: entry(["archive"])}
    page = served(marks=marks, answers=answers)
    assert chips(page) == ["All", "Asks 3", "Answers 1", "Saved 1", "Archived 2"]
    first = page.locator("#asks [data-labelled-id]").first
    assert first.get_attribute("data-labelled-id") == ITEM[3]  # pinned: at the top
    expect(row(page, 0)).to_have_count(0)
    expect(row(page, 7)).to_have_count(0)
    page.locator("#boxes .pick", has_text="Archived").tap()
    kept = page.locator("#kept [data-labelled-id]")
    assert [kept.nth(i).get_attribute("data-labelled-id") for i in range(2)] == [
        ITEM[0],
        ITEM[7],
    ]
    expect(row(page, 7).locator(".zodal-label-chip")).to_have_text("Archived · Filed")
    expect(row(page, 0).locator(".zodal-label-chip")).to_have_text("Archived")
    pressed = page.locator('#boxes .pick[aria-pressed="true"]')
    edge = pressed.bounding_box()
    assert (
        edge["x"] >= 0 and edge["x"] + edge["width"] <= PHONE["width"]
    )  # scrolled into sight
    # out of the archive: back in its lane
    row(page, 0).locator(".zodal-row-more").tap()
    page.locator('dialog.zodal-sheet [data-label="archive"]').tap()
    expect(page.locator(".undo-toast")).to_contain_text("Restored")
    assert chips(page)[-1] == "Archived 1"


def test_only_an_archived_item_can_be_deleted_and_the_toast_is_the_way_back(served):
    page = served("#lens=inbox&box=archive", marks={0: entry(["archive/done"])})
    row(page, 0).locator(".zodal-row-more").tap()
    last = page.locator("dialog.zodal-sheet .zodal-sheet-item").last
    assert last.get_attribute("data-action") == "delete"  # last, alone, after the labels
    last.tap()
    expect(row(page, 0)).to_have_count(0)
    wrote(page, served.store, 0, ["archive/done", "deleted"])
    assert chips(page) == [
        "All",
        "Asks 3",
        "Answers 1",
        "Archived 0",
    ]  # still where the owner was
    expect(page.locator("#kept .calm")).to_have_text("Nothing here now.")
    page.locator(".undo-toast").get_by_role("button", name="Undo").tap()
    wrote(page, served.store, 0, ["archive/done"])
    assert chips(page) == ["All", "Asks 3", "Answers 1", "Archived 1"]


def test_a_label_holds_in_this_browser_when_the_record_cannot_be_written(served):
    served.store.status = 500
    page = served()
    drag(page, row(page, 1), by=-330)
    expect(row(page, 1)).to_have_count(0)
    page.wait_for_timeout(300)
    assert served.store.puts == []
    served.store.status = 200
    again = (
        served()
    )  # the same snapshot, opened again: the label is still there, and is sent
    expect(row(again, 1)).to_have_count(0)
    assert chips(again) == ["All", "Asks 3", "Answers 1", "Archived 1"]
    wrote(again, served.store, 1, ["archive"])
    # a later snapshot whose record cleared it wins over what this browser kept
    later = served(marks={1: entry([], at="2099-01-01T00:00:00Z")})
    expect(row(later, 1)).to_have_count(1)


def test_a_page_with_no_store_keeps_labels_in_the_browser_alone(served):
    page = served(console=None)
    drag(page, row(page, 0), by=-330)
    expect(row(page, 0)).to_have_count(0)
    assert served.store.puts == []
    again = served(console=None)
    expect(row(again, 0)).to_have_count(0)


def test_keys_do_what_a_swipe_does_from_a_row_that_has_focus(served):
    page = served(touch=False)
    assert (
        row(page, 0).locator(".zodal-row-more").is_visible()
    )  # no touch: the menu is the way
    page.keyboard.press("e")  # nothing has focus in the list: nothing happens
    assert page.locator("#inbox [data-labelled-id]").count() == 4
    row(page, 0).locator("button.row").focus()
    page.keyboard.press("s")
    expect(row(page, 0).locator(".zodal-label-chip")).to_have_text("Saved")
    assert (
        page.evaluate(
            "document.activeElement.closest('[data-labelled-id]').dataset.labelledId"
        )
        == ITEM[0]
    )
    page.keyboard.press("e")
    expect(row(page, 0)).to_have_count(0)
    focused = page.evaluate(
        "document.activeElement.closest('[data-labelled-id]')?.dataset.labelledId"
    )
    assert focused == ITEM[1]  # the row that took its place, not the top of the page
    page.keyboard.press("z")
    expect(row(page, 0)).to_have_count(1)
    page.keyboard.press("l")
    expect(page.locator("dialog.zodal-sheet[open]")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("dialog.zodal-sheet")).to_have_count(0)


def test_archived_items_are_selected_and_deleted_or_restored_together(served):
    marks = {i: entry(["archive/done"]) for i in range(3)}
    page = served("#lens=inbox&box=archive", marks=marks)
    assert (
        page.locator("#kept .item-ask.item-away").count() == 3
    )  # no longer "waits on you"
    page.locator("#pick-on").tap()
    assert page.locator("#kept [data-labelled-id]").count() == 0  # ticked, not swiped
    bar = page.locator("#pickbar")
    assert page.locator("#boxes").is_hidden()  # the selection stands where the chips were
    assert (
        page.evaluate("getComputedStyle(document.querySelector('.under')).position")
        == "sticky"
    )
    assert bar.locator("#pick-off").inner_text() == "Cancel"  # not a label's name
    expect(bar.locator(".pick-count")).to_have_text("0 selected")
    assert bar.locator('[data-batch="delete"]').is_disabled()
    cards = page.locator("#kept .pick-row")
    cards.nth(0).locator(".item").tap(force=True)  # anywhere on the card ticks it
    cards.nth(1).locator("input").tap()
    expect(bar.locator(".pick-count")).to_have_text("2 selected")
    for button in bar.locator("button").all():
        size = button.bounding_box()
        assert size["height"] >= TARGET and size["width"] >= TARGET
    bar.locator('[data-batch="delete"]').tap()
    expect(page.locator("#kept .item")).to_have_count(1)
    toast = page.locator(".undo-toast")
    expect(toast).to_contain_text("2 deleted")
    wrote(page, served.store, 0, ["archive/done", "deleted"])
    wrote(page, served.store, 1, ["archive/done", "deleted"])
    toast.get_by_role("button", name="Undo").tap()  # one Undo for both
    expect(page.locator("#kept .item")).to_have_count(3)
    wrote(page, served.store, 0, ["archive/done"])
    wrote(page, served.store, 1, ["archive/done"])
    # all of them back into the inbox
    page.locator("#pick-on").tap()
    page.locator("#pick-all").tap()
    expect(page.locator("#pickbar .pick-count")).to_have_text("3 selected")
    page.locator('#pickbar [data-batch="restore"]').tap()
    expect(page.locator(".undo-toast")).to_contain_text("3 restored")
    assert page.locator("#pickbar").is_hidden() and page.locator("#boxes").is_visible()
    assert chips(page) == ["All", "Asks 4", "Answers 1", "Archived 0"]
    wrote(page, served.store, 2, [])
    page.locator(".undo-toast").get_by_role("button", name="Undo").tap()
    assert chips(page) == ["All", "Asks 1", "Answers 1", "Archived 3"]
    wrote(page, served.store, 2, ["archive/done"])


def test_on_a_wide_window_the_menu_opens_under_its_button(served):
    page = served(touch=False)
    more = row(page, 1).locator(".zodal-row-more")
    more.click()
    sheet = page.locator("dialog.zodal-sheet[open]")
    expect(sheet).to_have_attribute("data-anchored", "")
    button, panel, card = (
        more.bounding_box(),
        sheet.bounding_box(),
        row(page, 1).bounding_box(),
    )
    assert (
        panel["y"] >= button["y"] + button["height"] - 1
    )  # under it: the row stays in sight
    assert abs((panel["x"] + panel["width"]) - (button["x"] + button["width"])) <= 1
    assert panel["y"] + panel["height"] <= DESK["height"]
    assert card["y"] + 40 <= panel["y"]  # what the row says is still read above it


def test_the_chip_row_fades_where_more_lies_beyond_and_shows_a_new_chip(served):
    marks = {0: entry(["saved"]), 1: entry(["wait-for-bob"]), 2: entry(["ask-dana"])}
    page = served(marks=marks)
    bar = page.locator("#boxes")
    assert "fade-end" in bar.get_attribute("class")  # more chips than the phone is wide
    clock = page.locator("#fresh").bounding_box()
    assert bar.bounding_box()["x"] + bar.bounding_box()["width"] <= clock["x"] - 7
    drag(page, row(page, 3), by=-330)  # archive one: its chip appears, in sight
    chip = page.locator('#boxes [data-box="archive"]').bounding_box()
    edge = bar.bounding_box()
    assert (
        chip["x"] >= edge["x"]
        and chip["x"] + chip["width"] <= edge["x"] + edge["width"] + 1
    )
    assert "fade-start" in bar.get_attribute("class")


def test_leaving_a_selection_gives_the_chips_back(served):
    page = served(
        "#lens=inbox&box=archive", marks={0: entry(["archive"]), 1: entry(["archive"])}
    )
    page.locator("#pick-on").tap()
    expect(page.locator("#pickbar")).to_be_visible()
    box = page.locator("#pickbar").bounding_box()
    assert (
        box["x"] >= 0 and box["x"] + box["width"] <= PHONE["width"]
    )  # all of it on the phone
    page.locator("#pick-off").tap()
    expect(page.locator("#pickbar")).to_be_hidden()
    expect(page.locator("#boxes")).to_be_visible()
    expect(page.locator("#pick-on")).to_be_focused()
    page.locator("#pick-on").tap()
    page.locator(
        "#lenses .pick", has_text="Sessions"
    ).tap()  # another lens: the selection is over
    expect(page.locator("#pickbar")).to_be_hidden()
    assert "picking" not in (page.locator("body").get_attribute("class") or "")
