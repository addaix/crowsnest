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


def record(item, *, updated_at=T1, state="active", **ext):
    """An attention document as a verb or a page that keeps the record writes it;
    ``state=None`` for one a page made to hold labels alone, which says nothing else."""
    doc = {"id": item, "updated_at": updated_at}
    if state:
        doc["state"] = state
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


def test_a_hiding_label_lapses_when_the_session_says_the_same_words_again():
    """The revision is of the words: an ask repeated later is the same revision, and new."""
    held = entry(["archive/done", "saved"], at=T2)
    assert labels.effective(held, rev="r1", said_at=T1) == held["ids"]
    assert labels.effective(held, rev="r1", said_at=T3) == ["saved"]
    # a bare date or an unknown time is no instant: it brings nothing back
    assert labels.effective(held, rev="r1", said_at="2026-01-02") == held["ids"]
    assert labels.effective(held, rev="r1", said_at="") == held["ids"]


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
    # what takes the item out of view is never the label that falls off the end
    kept = labels.read_entry(record(ITEM[0], labels=entry([*too_many, "archive/done"])))
    assert "archive/done" in kept["ids"] and len(kept["ids"]) == labels.MAX_LABELS


def test_a_label_cannot_take_the_name_of_a_list_or_of_delete():
    """A label typed "Asks" or "Deleted" would take the item off a list it does not name."""
    doc = record(ITEM[0], labels=entry(["asks", "answers", "all", "main", "idée", "c++"]))
    assert labels.read_entry(doc)["ids"] == ["idée", "c++"]
    assert set(labels.RESERVED) <= set(labels.SCHEME["reserved"])
    assert labels.DELETED in [mark["id"] for mark in labels.SCHEME["marks"]]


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


def test_a_document_a_page_made_for_labels_never_replaces_a_record():
    """The page's store had no record of the item, so the page made a document to hold
    the labels. It says nothing of the owner's attention: a record marked done here stays
    done, and takes the labels."""
    done = {"id": ITEM[0], "updated_at": T1, "state": "done", "done_rev": "r1"}
    made = record(ITEM[0], updated_at=T3, state=None, labels=entry(["saved"], at=T3))
    store = {ITEM[0]: dict(done)}
    assert attention.import_docs([made], store=store) == {
        "written": 0,
        "kept": 1,
        "total": 1,
    }
    assert store[ITEM[0]]["state"] == "done" and store[ITEM[0]]["updated_at"] == T1
    assert store[ITEM[0]]["ext"]["labels"] == entry(["saved"], at=T3)
    # and the page stamps what it makes older than any record, so the record wins there too
    made = record(
        ITEM[1], updated_at=labels.NO_RECORD_AT, state=None, labels=entry(["x"])
    )
    store = {ITEM[1]: made}
    later = {"id": ITEM[1], "updated_at": T1, "state": "done", "done_rev": "r1"}
    assert attention.import_docs([later], store=store)["written"] == 1
    assert store[ITEM[1]]["state"] == "done"
    assert store[ITEM[1]]["ext"]["labels"] == entry(["x"])


def test_an_entry_whose_stamp_cannot_be_read_gives_way_to_one_that_can():
    for bad in ("garbage", None, "2026-01-01T10:00:00"):  # the last has no offset
        mine = {"ids": ["archive"], "rev": "r1"}
        if bad is not None:
            mine["at"] = bad
        store = {ITEM[0]: record(ITEM[0], updated_at=T3, labels=mine)}
        attention.import_docs(
            [record(ITEM[0], updated_at=T1, labels=entry([], at=T2))], store=store
        )
        assert store[ITEM[0]]["ext"]["labels"] == entry([], at=T2), bad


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
    made = record(
        ITEM[2], updated_at=labels.NO_RECORD_AT, state=None, labels=entry(["saved"])
    )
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
    # the deleted one is carried too: the page lists it under Deleted, to be restored
    assert set(rows) == {ITEM[1], ITEM[2], ITEM[3], ITEM[4], ITEM[5]}
    assert rows[ITEM[4]]["labels"] == ["deleted", "archive"]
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
        "session:s0": {
            "item": ITEM[0],
            "rev": "r0",
            "said": "",
            "ids": ["saved"],
            "at": T2,
        }
    }
    assert config["no_record_at"] == labels.NO_RECORD_AT
    assert config["reference"] == "crowsnest item"
    assert "ZodalLabelledRows" in html and "UndoToast" in html


def test_the_page_is_built_from_the_record_end_to_end(tmp_path):
    """Store -> ``tools.relations_page`` -> the page's config: an archived ask is carried
    with its label, and one whose session spoke after the label is back in the inbox."""
    from crowsnest import tools
    from crowsnest.rows import dflt_row_context

    config = tmp_path / "none.toml"
    ctx = dflt_row_context(config=config)
    rows = _rows()  # every ask was said at 11:00
    items = [ctx.item(row) for row in rows]
    store = {
        items[0]: record(
            items[0], labels=entry(["archive/done"], rev=ctx.rev(rows[0]), at=T3)
        ),
        items[1]: record(
            items[1], labels=entry(["archive", "saved"], rev=ctx.rev(rows[1]), at=T1)
        ),
    }
    made = tools.relations_page(
        rows=rows,
        config=config,
        sources=[],
        store=store,
        as_of="2026-01-01T12:00:00+00:00",
    )
    asks = _config(made["html"])["labels"]["asks"]
    assert (
        asks["session:s0"]["ids"] == ["archive/done"] and asks["session:s0"]["at"] == T3
    )
    assert asks["session:s1"]["ids"] == [
        "saved"
    ]  # archived at 10:00, asked again at 11:00
    assert asks["session:s1"]["said"] == "2026-01-01T11:00:00+00:00"
    # a ledger's last write moves at every turn, whatever the session says: it is no
    # sign that the session asked again, and an archived ask stays archived
    for row_ in rows:
        row_["verdict"]["said_at_basis"] = "ledger written"
    made = tools.relations_page(
        rows=rows, config=config, sources=[], store=store, as_of="2026-01-01T12:00:00Z"
    )
    asks = _config(made["html"])["labels"]["asks"]
    assert asks["session:s1"]["ids"] == ["archive", "saved"]
    assert asks["session:s1"]["said"] == ""
    assert asks["session:s2"]["ids"] == [] and asks["session:s2"]["at"] == ""


VENDORED = [LABELS_LIBRARY, TOAST_LIBRARY, "undo-toast.css"]


@pytest.mark.parametrize("name", VENDORED)
def test_a_vendored_file_starts_with_its_notice(name):
    """Name, version, licence and holder on the first line, so they are in every page
    built from the file; the version is the one ``VENDORED.md`` records."""
    from crowsnest.relations_page import _DATA

    first = (_DATA / name).read_text(encoding="utf-8").splitlines()[0]
    assert first.startswith("/*!") and first.endswith("*/")
    # where it comes from, written without a scheme in the style sheet: the page's head
    # must hold no address at all (the doctest of ``crowsnest.relations_page``)
    assert "Copyright" in first and "MIT" in first and "github.com/" in first
    versions = re.findall(r"(@?[\w/-]+) (\d+\.\d+\.\d+)", first)
    assert versions, first
    recorded = (_DATA / "VENDORED.md").read_text(encoding="utf-8")
    for package, version in versions:
        row_ = next(line for line in recorded.splitlines() if f"`{package}`" in line)
        assert version in row_, (package, version)
    if name == LABELS_LIBRARY:
        assert "Apache-2.0" in first
        assert "Apache License" in (_DATA / "labelled-rows.Apache-2.0.txt").read_text()


@pytest.mark.parametrize("name", VENDORED)
def test_a_vendored_file_can_sit_inside_the_page(name):
    """Inlined in a ``<script>`` or ``<style>`` element: nothing in it may close one."""
    from crowsnest.relations_page import _DATA

    text = (_DATA / name).read_text(encoding="utf-8").lower()
    assert "</script" not in text and "</style" not in text and "<!--" not in text


def test_an_item_is_found_by_its_id_with_what_its_session_asks(tmp_path):
    """``tools.item`` itself, on rows as triage gives them: the ask is in the verdict."""
    from crowsnest import tools
    from crowsnest.rows import dflt_row_context

    config = tmp_path / "none.toml"
    ctx = dflt_row_context(config=config)
    rows = _rows()
    wanted = ctx.item(rows[2])
    store = {wanted: record(wanted, labels=entry(["saved"], rev=ctx.rev(rows[2]), at=T3))}
    found = tools.item(wanted[:8], config=config, rows=rows, asked=[], store=store)
    assert found["kind"] == "ask" and found["item"] == wanted
    assert found["ask"] == "choose between the two ways of doing thing 2"
    assert found["status"] == "needs_you" and found["why"] == "decision"
    assert found["said_at"] == "2026-01-01T11:00:00+00:00"
    assert found["labels"] == ["saved"]
    working = tools.item(ctx.item(rows[5]), config=config, rows=rows, asked=[], store={})
    assert working["ask"] == "" and working["status"] == "working"
    with pytest.raises(KeyError):
        tools.item("0" * 8, config=config, rows=rows, asked=[], store={})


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
                "said_at_basis": "transcript",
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
        if "said" in held:  # when the session last spoke, as the snapshot says it
            out[f"session:s{i}"]["said"] = held["said"]
        if "ids" in held:
            out[f"session:s{i}"].update(ids=held["ids"], at=held["at"])
    return out


class FakeStore:
    """The console store's attention documents, in memory, and what the page wrote."""

    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.status = 200
        self.puts: list[tuple[str, dict]] = []
        self.meanwhile = []  # what another page does just before each write lands

    def handle(self, route):
        request = route.request
        path = re.sub(r"^https?://[^/]+", "", request.url).split("?")[0]
        found = re.fullmatch(re.escape(STORE) + r"/docs/attention/([0-9a-f-]{36})", path)
        if not found:
            return route.fulfill(status=404, body="")
        if self.status != 200:
            return route.fulfill(status=self.status, body="")
        item = found.group(1)
        version = json.dumps(self.docs.get(item), sort_keys=True).encode().hex()
        if request.method == "PUT":
            if self.meanwhile:
                self.meanwhile.pop(0)(self.docs, item)
                version = json.dumps(self.docs.get(item), sort_keys=True).encode().hex()
            wanted = request.headers.get("if-match")
            if (wanted and wanted != f'"{version}"') or (
                request.headers.get("if-none-match") and item in self.docs
            ):
                return route.fulfill(status=412, body="")
            self.docs[item] = json.loads(request.post_data or "{}")
            self.puts.append((item, self.docs[item]))
            return route.fulfill(
                status=200, content_type="application/json", body=json.dumps({"id": item})
            )
        if item not in self.docs:
            return route.fulfill(status=404, body="")
        body = json.dumps({"id": item, "data": self.docs[item]})
        headers = {"content-type": "application/json", "x-doc-version": version}
        return route.fulfill(status=200, headers=headers, body=body)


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
    expect(page.locator(".undo-toast")).to_contain_text("Back in the inbox")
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
    # nothing ticked: the actions can be reached, and say what they wait for
    assert bar.locator('[data-batch="delete"]').get_attribute("aria-disabled") == "true"
    bar.locator('[data-batch="delete"]').tap(force=True)
    expect(bar.locator(".pick-count")).to_have_text("Tick items first")
    assert served.store.puts == []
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
    assert page.locator('#pickbar [data-batch="restore"]').inner_text() == "Unarchive"
    page.locator('#pickbar [data-batch="restore"]').tap()
    expect(page.locator(".undo-toast")).to_contain_text("3 back in the inbox")
    assert page.locator("#pickbar").is_hidden() and page.locator("#boxes").is_visible()
    assert chips(page) == ["All", "Asks 4", "Answers 1", "Archived 0"]
    wrote(page, served.store, 2, [])
    page.locator(".undo-toast").get_by_role("button", name="Undo").tap()
    assert chips(page) == ["All", "Asks 1", "Answers 1", "Archived 3"]
    wrote(page, served.store, 2, ["archive/done"])


def test_what_was_deleted_is_listed_and_comes_back_from_there(served):
    """Delete takes an item off every list, never out of reach: the archive ends with the
    way to what was deleted, long after the toast is gone."""
    # the only archived item was deleted: the archive stays, as the way to it
    only = served("#lens=inbox", marks={0: entry(["archive", "deleted"])})
    assert chips(only) == ["All", "Asks 3", "Answers 1", "Archived 0"]
    only.locator("#boxes .pick", has_text="Archived").tap()
    expect(only.locator("#kept .to-all")).to_have_text("1 deleted")
    # a deleted answer is carried by the snapshot, and listed
    answers = inbox_answers(
        [question(6), question(7)],
        labels={ITEM[7]: entry(["archive", "deleted"], rev="r7")},
    )
    carried = served("#lens=inbox&box=deleted", answers=answers)
    expect(row(carried, 7)).to_have_count(1)
    marks = {0: entry(["archive/done", "deleted"]), 1: entry(["archive"])}
    page = served("#lens=inbox&box=archive", marks=marks)
    assert chips(page) == ["All", "Asks 2", "Answers 1", "Archived 1"]
    expect(row(page, 0)).to_have_count(0)
    to_deleted = page.locator("#kept .to-all")
    expect(to_deleted).to_have_text("1 deleted")
    to_deleted.tap()
    assert "box=deleted" in page.url
    assert chips(page)[-1] == "Deleted 1"
    expect(row(page, 0)).to_have_count(1)
    row(page, 0).locator(".zodal-row-more").tap()
    last = page.locator("dialog.zodal-sheet .zodal-sheet-item").last
    assert last.get_attribute("data-action") == "undelete"
    expect(last).to_contain_text("Restore")
    last.tap()
    wrote(page, served.store, 0, ["archive/done"])
    expect(page.locator(".undo-toast")).to_contain_text("Restored")
    assert chips(page) == ["All", "Asks 2", "Answers 1", "Archived 2"]


def test_a_labels_list_is_a_step_back_returns_from(served):
    """A label's list is a place gone to: Back returns to where it was opened from, not
    off the page. The lanes stay one screen: choosing one adds nothing to go back through."""
    marks = {0: entry(["archive"]), 1: entry(["archive", "deleted"])}
    page = served("#lens=inbox", marks=marks)
    pressed = page.locator('#boxes .pick[aria-pressed="true"]')
    entries = page.evaluate("history.length")
    page.locator(
        "#boxes .pick", has_text="Asks"
    ).tap()  # a lane: the same screen, filtered
    assert "box=asks" in page.url and page.evaluate("history.length") == entries
    page.locator("#boxes .pick", has_text="Archived").tap()  # a label's list: a place
    assert "box=archive" in page.url
    page.locator("#kept .to-all").tap()  # and what was deleted, from there
    assert "box=deleted" in page.url
    page.go_back()
    expect(pressed).to_contain_text("Archived")
    page.go_back()
    expect(pressed).to_contain_text("Asks")
    assert page.url.startswith(ORIGIN)


def test_several_at_once_are_one_change_the_undo_key_takes_back(served):
    page = served(
        "#lens=inbox&box=saved",
        marks={0: entry(["saved"]), 1: entry(["saved/pinned"]), 2: entry(["saved"])},
        touch=False,
    )
    page.locator("#pick-on").click()
    bar = page.locator("#pickbar")
    assert [b.inner_text() for b in bar.locator("[data-batch]").all()] == [
        "Unsave",
        "Archive",
    ]
    page.locator("#pick-all").click()
    bar.locator('[data-batch="archive"]').click()
    expect(page.locator(".undo-toast")).to_contain_text("3 archived")
    wrote(page, served.store, 1, ["archive"])  # archived is no longer saved
    assert chips(page) == ["All", "Asks 1", "Answers 1", "Saved 0", "Archived 3"]
    # the key takes back the same change as the toast: all three, once, each as it was
    page.locator("#inbox").press("z")
    wrote(page, served.store, 0, ["saved"])
    wrote(page, served.store, 1, ["saved/pinned"])
    wrote(page, served.store, 2, ["saved"])
    assert chips(page) == ["All", "Asks 4", "Answers 1", "Saved 3"]
    # Escape leaves a selection
    page.locator("#pick-on").click()
    expect(bar).to_be_visible()
    page.keyboard.press("Escape")
    expect(bar).to_be_hidden()


def test_a_label_that_could_not_be_sent_is_said_and_can_be_sent_again(served):
    served.store.status = 500
    page = served()
    expect(page.locator("#inbox .unsent")).to_be_hidden()
    drag(page, row(page, 1), by=-330)
    notice = page.locator("#inbox .unsent")
    expect(notice).to_contain_text("1 label is kept on this device only")
    served.store.status = 200
    notice.get_by_role("button", name="Retry").tap()
    wrote(page, served.store, 1, ["archive"])
    expect(notice).to_be_hidden()
    # signed out: the way on is to sign in, not to try again
    served.store.status = 401
    drag(page, row(page, 2), by=-330)
    expect(notice).to_contain_text("you are signed out")
    expect(notice.get_by_role("button", name="Sign in")).to_be_visible()


def test_a_label_never_undoes_what_another_page_wrote_in_the_same_moment(served):
    """#625: the document changes between this page's read and its write."""
    served.store.docs[ITEM[1]] = record(ITEM[1])

    def done_elsewhere(docs, item):
        docs[item] = {**docs[item], "state": "done", "updated_at": T2}

    served.store.meanwhile.append(done_elsewhere)
    page = served()
    drag(page, row(page, 1), by=-330)
    wrote(page, served.store, 1, ["archive"])
    assert served.store.docs[ITEM[1]]["state"] == "done"
    # a store with no room says so, rather than that it cannot be reached
    served.store.status = 507
    drag(page, row(page, 2), by=-330)
    expect(page.locator("#inbox .unsent")).to_contain_text("the record is full")


def test_a_label_set_here_is_the_later_act_whatever_another_clock_stamped(served):
    """The record holds a labels entry stamped ahead of this clock. What the owner does now
    is still the later act: it is written, with a stamp after the one it replaces."""
    ahead = "2099-01-01T00:00:00.000Z"
    served.store.docs[ITEM[1]] = record(ITEM[1], labels=entry(["saved"], at=ahead))
    page = served(marks={1: entry(["saved"], at=T2)})
    drag(page, row(page, 1), by=-330)
    held = wrote(page, served.store, 1, ["archive"])
    assert held["at"] > ahead
    assert served.store.docs[ITEM[1]]["state"] == "active"  # the record kept what it had
    # an item the record did not know: the document made for its labels is no record
    drag(page, row(page, 2), by=-330)
    wrote(page, served.store, 2, ["archive"])
    assert served.store.docs[ITEM[2]]["updated_at"] == labels.NO_RECORD_AT
    assert "state" not in served.store.docs[ITEM[2]]


def test_two_tabs_with_a_store_agree_and_then_fall_silent(served):
    """Both tabs hold the entry; one sends it. They must end with the same thing, marked
    sent, and stop writing: two tabs answering each other's writes would never end."""
    one, two = served(), served()
    for tab in (one, two):
        tab.evaluate(
            "() => { window.__writes = 0; addEventListener('storage', () => { window.__writes += 1; }); }"
        )
    drag(one, row(one, 0), by=-330)
    wrote(one, served.store, 0, ["archive"])
    expect(row(two, 0)).to_have_count(0)
    one.wait_for_timeout(600)
    before = [tab.evaluate("window.__writes") for tab in (one, two)]
    one.wait_for_timeout(1000)
    assert [tab.evaluate("window.__writes") for tab in (one, two)] == before
    assert max(before) < 10
    kept = two.evaluate("() => JSON.parse(localStorage.getItem('crowsnest.labels.v1'))")
    assert kept[ITEM[0]]["sent"] is True
    assert len(served.store.puts) == 1


def test_a_write_whose_answer_was_lost_and_one_made_elsewhere_since(served):
    """Left unsent from an earlier visit. The record already holds the same entry: it was
    written, and is marked sent. The record holds a newer one: that one stands, and shows."""
    stored = entry(["archive"], rev="r0", at=T2)
    newer = entry(["saved/pinned"], rev="r1", at="2099-01-01T00:00:00.000Z")
    served.store.docs[ITEM[0]] = record(ITEM[0], labels=stored)
    served.store.docs[ITEM[1]] = record(ITEM[1], labels=newer)
    seed = served(console=None)
    left = {
        ITEM[0]: {**stored, "sent": False},
        ITEM[1]: {**entry(["archive"], rev="r1", at=T2), "sent": False},
    }
    seed.evaluate(
        "(v) => localStorage.setItem('crowsnest.labels.v1', JSON.stringify(v))", left
    )
    page = served()
    expect(row(page, 0)).to_have_count(0)  # archived, as the record says
    expect(row(page, 1).locator(".zodal-label-chip")).to_have_text("Saved · Pinned")
    page.wait_for_timeout(300)
    assert served.store.puts == []
    kept = page.evaluate("() => JSON.parse(localStorage.getItem('crowsnest.labels.v1'))")
    assert kept[ITEM[0]]["sent"] is True and kept[ITEM[1]]["ids"] == ["saved/pinned"]


def test_the_undo_key_still_answers_when_the_last_row_has_left(served):
    page = served("#lens=inbox&box=archive", marks={0: entry(["archive"])}, touch=False)
    row(page, 0).locator("button.row").focus()
    page.keyboard.press("e")  # out of the archive: the list is empty
    expect(row(page, 0)).to_have_count(0)
    page.keyboard.press("z")
    expect(row(page, 0)).to_have_count(1)


def test_one_label_more_than_the_record_keeps_is_refused(served):
    many = [f"l{i}" for i in range(labels.MAX_LABELS)]
    page = served(marks={1: entry(many)})
    row(page, 1).locator(".zodal-row-more").tap()
    page.locator("dialog.zodal-sheet [data-new]").tap()
    field = page.locator("dialog.zodal-sheet input")
    field.fill("One more")
    field.press("Enter")
    page.wait_for_timeout(400)
    assert served.store.puts == []
    assert row(page, 1).locator(".zodal-label-chip").count() == labels.MAX_LABELS


def test_two_tabs_of_the_page_keep_one_set_of_labels(served):
    one, two = served(console=None), served(console=None)
    drag(one, row(one, 0), by=-330)
    expect(row(two, 0)).to_have_count(0)  # told at once, with no reload
    drag(two, row(two, 1), by=-330)
    expect(row(one, 1)).to_have_count(0)
    kept = one.evaluate("() => JSON.parse(localStorage.getItem('crowsnest.labels.v1'))")
    assert sorted(kept) == [ITEM[0], ITEM[1]]  # neither tab wrote over the other


def test_an_archived_ask_is_back_when_its_session_asks_the_same_words_again(served):
    page = served(console=None)
    drag(page, row(page, 0), by=-330)
    expect(row(page, 0)).to_have_count(0)
    same = served(console=None, marks={0: {"said": T1}})  # spoke before the label
    expect(row(same, 0)).to_have_count(0)
    again = served(console=None, marks={0: {"said": "2099-01-01T00:00:00Z"}})
    expect(row(again, 0)).to_have_count(1)
    # this device's clock is behind the one that stamped what the session said: a label
    # set after reading it still holds when the same snapshot is opened again
    ahead = {1: {"said": "2099-06-01T00:00:00Z"}}
    behind = served(console=None, marks=ahead)
    drag(behind, row(behind, 1), by=-330)
    expect(row(behind, 1)).to_have_count(0)
    expect(row(served(console=None, marks=ahead), 1)).to_have_count(0)


def test_the_count_in_the_sentence_is_the_count_on_the_chip(served):
    page = served()
    expect(page.locator("#sentence")).to_contain_text("4 decisions wait on you")
    drag(page, row(page, 1), by=-330)
    expect(page.locator("#sentence")).to_contain_text("3 decisions wait on you")
    assert "Asks 3" in chips(page)


def test_the_scheme_passes_the_components_own_check_and_keeps_its_names(served):
    page = served()
    problems = page.evaluate(
        "() => ZodalLabelledRows.logic.labelSchemeProblems("
        "JSON.parse(document.getElementById('relations-config').textContent).labels.scheme)"
    )
    assert problems == []
    # a label typed with the name of a list, or of Delete, is refused: it would move the item
    for typed in ("Deleted", "Asks"):
        row(page, 1).locator(".zodal-row-more").tap()
        page.locator("dialog.zodal-sheet [data-new]").tap()
        field = page.locator("dialog.zodal-sheet input")
        field.fill(typed)
        field.press("Enter")
        expect(page.locator("dialog.zodal-sheet")).to_be_visible()  # still asking
        page.keyboard.press("Escape")
        expect(row(page, 1).locator(".zodal-label-chip")).to_have_count(0)
    assert served.store.puts == []


def test_a_pinned_answer_already_read_takes_no_unread_answers_place(served):
    answers = inbox_answers(
        [question(4), question(5), question(6), {**question(7), "unread": False}],
        labels={ITEM[7]: entry(["saved/pinned"], rev="r7")},
    )
    page = served("#lens=inbox", answers=answers)
    shown = page.locator("#answers [data-labelled-id]")
    ids = [shown.nth(i).get_attribute("data-labelled-id") for i in range(shown.count())]
    assert len(ids) == 2 and ITEM[7] not in ids  # the two newest unread ones
    page.locator("#boxes .pick", has_text="Answers").tap()
    first = page.locator("#answers [data-labelled-id]").first
    assert first.get_attribute("data-labelled-id") == ITEM[7]  # pinned: first in its list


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


def hold(page, locator, *, ms=650):
    """One finger down on ``locator``, kept still for ``ms``, then lifted."""
    box = locator.bounding_box()
    at = {"x": box["x"] + 60, "y": box["y"] + 20}
    cdp = page.context.new_cdp_session(page)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [at]})
    page.wait_for_timeout(ms)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    page.wait_for_timeout(100)


def test_asks_and_answers_are_ticked_in_the_inbox_itself(served):
    """#623: the main lanes have the same selection as a label's list."""
    page = served("#lens=inbox")
    expect(page.locator("#pick-on")).to_have_count(1)  # one Select for the screen
    page.locator("#pick-on").tap()
    bar = page.locator("#pickbar")
    assert [b.inner_text() for b in bar.locator("button").all()] == [
        "All",
        "Archive",
        "More",
        "Cancel",
    ]
    for button in bar.locator("button").all():
        size = button.bounding_box()
        assert size["height"] >= TARGET and size["width"] >= TARGET
    # what can be ticked is what is on the screen: three asks and the answer, no way on
    assert page.locator(".pick-row").count() == 4
    assert page.locator("#not-waiting").count() == 0
    page.locator("#pick-all").tap()
    expect(bar.locator(".pick-count")).to_have_text("4 selected")
    bar.locator('[data-batch="archive"]').tap()
    expect(page.locator(".undo-toast")).to_contain_text("4 archived")
    assert bar.is_hidden()
    wrote(page, served.store, 6, ["archive"])
    assert chips(page) == ["All", "Asks 1", "Answers 0", "Archived 4"]
    page.locator(".undo-toast").get_by_role("button", name="Undo").tap()
    wrote(page, served.store, 6, [])
    assert chips(page) == ["All", "Asks 4", "Answers 1"]
    # a selection belongs to its list: changing lists ends it
    page.locator("#pick-on").tap()
    page.locator("#pick-off").tap()
    page.locator("#boxes .pick", has_text="Asks").tap()
    assert page.locator(".pick-row").count() == 0


def test_a_card_held_with_a_finger_starts_a_selection_with_it_ticked(served):
    page = served()
    hold(page, row(page, 1))
    expect(page.locator("#pickbar .pick-count")).to_have_text("1 selected")
    assert page.locator(f'input[data-pick="{ITEM[1]}"]').is_checked()
    assert page.locator("#sheet").is_hidden()  # the lift opened nothing
    page.locator(f'input[data-pick="{ITEM[2]}"]').tap()  # and the next tap is heard
    expect(page.locator("#pickbar .pick-count")).to_have_text("2 selected")
    page.locator("#pick-off").tap()
    # a short press opens the ask, as before
    row(page, 1).locator("button.row").tap()
    expect(page.locator("#sheet")).to_be_visible()


def test_the_mouse_and_the_key_start_a_selection(served):
    page = served(touch=False)
    start = row(page, 2).locator(".pick-start")
    assert start.evaluate("b => getComputedStyle(b).opacity") == "0"
    row(page, 2).hover()
    assert start.evaluate("b => getComputedStyle(b).opacity") == "1"
    start.click()
    assert page.locator(f'input[data-pick="{ITEM[2]}"]').is_checked()
    page.keyboard.press("Escape")
    row(page, 0).locator("button.row").press("x")
    tick = page.locator(f'input[data-pick="{ITEM[0]}"]')
    assert tick.is_checked()
    expect(tick).to_be_focused()


def test_every_label_and_both_copies_have_a_form_for_several(served):
    marks = {0: entry(["saved", "mine"]), 1: entry(["saved"])}
    page = served(marks=marks, touch=False)

    def tick(*items):
        page.locator("#pick-on").click()
        for i in items:
            page.locator(f'input[data-pick="{ITEM[i]}"]').check()
        page.locator("#pick-more").click()
        return page.locator("dialog.zodal-sheet")

    sheet = tick(0, 1)
    expect(sheet.locator(".zodal-sheet-title")).to_have_text("2 selected")
    # off is offered only for what every one of them holds; what some hold is said
    expect(sheet.locator('[data-label="saved"]')).to_contain_text("Unsave")
    some = sheet.locator('[data-label="mine"]')
    expect(some).to_have_attribute("aria-pressed", "mixed")
    expect(some).to_contain_text("1 of 2 has it")
    sheet.locator('[data-label="mine"]').click()  # put on the one that lacks it
    expect(page.locator(".undo-toast")).to_have_count(0)  # one change, shown by its chip
    wrote(page, served.store, 1, ["saved", "mine"])
    tick(0, 1).locator('[data-label="mine"]').click()  # now on both: taken off both
    expect(page.locator(".undo-toast")).to_contain_text("Label removed from 2")
    wrote(page, served.store, 0, ["saved"])
    tick(0, 1).locator('[data-label="archive/done"]').click()
    expect(page.locator(".undo-toast")).to_contain_text("2 archived · done")
    wrote(page, served.store, 1, ["archive/done"])
    # a label of one's own, new
    sheet = tick(2, 3)
    sheet.locator("[data-new]").click()
    sheet.locator('input[type="text"]').fill("Tax")
    sheet.locator('button[type="submit"]').click()
    expect(page.locator(".undo-toast")).to_contain_text("2 labelled Tax")
    wrote(page, served.store, 3, ["tax"])
    # one reference per item, one block
    sheet = tick(2, 3)
    sheet.locator('[data-action="copy-ref"]').click()
    expect(sheet.locator('[data-action="copy-ref"]')).to_contain_text("2 copied")
    expect(page.locator("#pickbar")).to_be_hidden()  # copied, and the list is back
    text = page.evaluate("window.__copied")[-1]
    assert text.count("Full text: crowsnest item ") == 2 and ITEM[2] in text
    wrote(page, served.store, 2, ["tax", "copied"])
    # the row's own menu says when
    row(page, 2).locator(".zodal-row-more").click()
    expect(page.locator('[data-action="copy-ref"]')).to_contain_text("Copied ")


def test_items_that_are_full_of_labels_are_counted_apart(served):
    full = [f"l{i}" for i in range(12)]
    page = served(marks={0: entry(full), 1: entry(full)}, touch=False)

    def save(*items):
        page.locator("#pick-on").click()
        for i in items:
            page.locator(f'input[data-pick="{ITEM[i]}"]').check()
        page.locator("#pick-more").click()
        page.locator('dialog.zodal-sheet [data-label="saved"]').click()

    save(0, 2)
    expect(page.locator(".undo-toast")).to_contain_text(
        "Saved. 1 not changed: an item holds at most 12 labels"
    )
    wrote(page, served.store, 2, ["saved"])
    # none of them could: it is said under the bar, and the ticks stay
    save(0, 1)
    expect(page.locator("#pick-note")).to_contain_text("2 not changed")
    expect(page.locator("#pickbar .pick-count")).to_have_text("2 selected")
    assert page.locator(".pick-row input:checked").count() == 2
    page.locator(f'input[data-pick="{ITEM[1]}"]').uncheck()
    expect(page.locator("#pick-note")).to_be_hidden()  # it spoke of the last press


def test_leaving_the_menu_keeps_the_ticks(served):
    page = served(touch=False)
    page.locator("#pick-on").click()
    page.locator(f'input[data-pick="{ITEM[1]}"]').check()
    page.locator("#pick-more").click()
    expect(page.locator("dialog.zodal-sheet")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("dialog.zodal-sheet")).to_have_count(0)
    assert page.locator(f'input[data-pick="{ITEM[1]}"]').is_checked()
    page.keyboard.press("Escape")  # the next one leaves the selection
    expect(page.locator("#pickbar")).to_be_hidden()


def test_the_way_out_stays_on_a_phones_screen_in_every_list(served):
    marks = {0: entry(["saved"]), 1: entry(["archive"]), 2: entry(["a-long-label"])}
    page = served(marks=marks)
    for size in (PHONE["width"], 320):
        page.set_viewport_size({"width": size, "height": 700})
        for box in ("all", "asks", "answers", "saved", "archive", "a-long-label"):
            page.locator(f'#boxes [data-box="{box}"]').tap()
            page.locator("#pick-on").tap()
            page.locator("#pick-all").tap()
            way_out = page.locator("#pick-off").bounding_box()
            assert way_out["x"] >= 0 and way_out["x"] + way_out["width"] <= size, box
            assert way_out["height"] >= TARGET
            page.locator("#pick-off").tap()
            expect(page.locator("#pickbar")).to_be_hidden()


def test_the_rest_of_a_lane_can_be_ticked_from_the_first_screen(served):
    """The heading counts what the list does not show: the way on stays, and keeps ticks."""
    page = served("#lens=inbox")
    ticks = page.locator("#asks input[data-pick]")
    rest = page.locator("#asks .to-all")
    expect(rest).to_have_text("1 more ask")
    page.locator("#pick-on").tap()
    page.locator(f'input[data-pick="{ITEM[0]}"]').check()
    expect(rest).to_have_text("1 more ask")
    expect(ticks).to_have_count(3)
    rest.tap()
    expect(ticks).to_have_count(4)
    expect(rest).to_have_count(0)
    assert page.locator(f'input[data-pick="{ITEM[0]}"]').is_checked()
    page.locator("#pick-off").tap()
    expect(rest).to_have_count(1)  # the short screen is back


def test_the_row_keys_act_on_what_is_ticked(served):
    page = served(touch=False)
    count = page.locator("#pickbar .pick-count")
    row(page, 0).locator("button.row").press("x")
    page.locator(f'input[data-pick="{ITEM[1]}"]').press("x")
    expect(count).to_have_text("2 selected")
    page.keyboard.press("x")
    expect(count).to_have_text("1 selected")
    page.keyboard.press("x")
    page.keyboard.press("s")
    wrote(page, served.store, 0, ["saved"])
    wrote(page, served.store, 1, ["saved"])
    row(page, 0).locator("button.row").press("x")
    page.keyboard.press("e")
    expect(row(page, 0)).to_have_count(0)


def test_the_keys_are_shown_beside_what_they_do_on_a_wide_window(served):
    page = served(touch=False)
    keys = page.evaluate("ZodalLabelledRows.DEFAULT_LABELLED_KEYS")
    more = row(page, 0).locator(".zodal-row-more")
    assert keys["menu"].upper() in more.get_attribute("title")
    more.click()
    for label, side in (("archive", "trailing"), ("saved", "leading")):
        shown = page.locator(f'dialog [data-label="{label}"]').evaluate(
            "b => getComputedStyle(b, '::after').content"
        )
        assert shown.strip('"') == keys[side].upper()


def test_the_menu_and_the_selection_hold_in_a_right_to_left_page(served):
    page = served(touch=False)
    page.evaluate("document.documentElement.dir = 'rtl'")
    more = row(page, 0).locator(".zodal-row-more")
    more.click()
    sheet = page.locator("dialog.zodal-sheet")
    box, button = sheet.bounding_box(), more.bounding_box()
    assert abs(box["x"] - button["x"]) <= 2  # it opens from the button, on its own side
    assert box["x"] >= 0 and box["x"] + box["width"] <= DESK["width"]
    page.keyboard.press("Escape")
    page.locator("#pick-on").click()
    assert page.evaluate("document.documentElement.scrollWidth") <= DESK["width"]
    tick = page.locator(".pick-row input").first.bounding_box()
    card = page.locator(".pick-row .item").first.bounding_box()
    assert tick["x"] > card["x"]  # the tick stands before the card, on the right


def held(served, page, *items, until):
    """Wait for the store to hold these labels of ``items`` (``None``: never written)."""
    for _ in range(40):
        docs = [served.store.docs.get(ITEM[i]) or {} for i in items]
        found = [((d.get("ext") or {}).get("labels") or {}).get("ids") for d in docs]
        if found == until:
            return
        page.wait_for_timeout(50)
    raise AssertionError(f"{found} is not {until}")


def tick(page, *items):
    page.locator("#pick-on").click()
    for i in items:
        page.locator(f'input[data-pick="{ITEM[i]}"]').check()


SAVED_TWO_WAYS = {0: entry(["saved/pinned"]), 1: entry(["saved/follow-up"])}


def test_saving_several_never_makes_a_kept_label_less(served):
    """Pinned and to follow up are both saved: "Save" passes them over, or takes both off."""
    page = served(marks=SAVED_TWO_WAYS, touch=False)
    tick(page, 0, 1, 2)
    page.keyboard.press("s")
    expect(page.locator("#pickbar")).to_be_hidden()
    held(served, page, 0, 1, 2, until=[None, None, ["saved"]])  # the two: not touched


def test_a_family_every_ticked_item_holds_is_offered_as_off(served):
    page = served("#lens=inbox&box=saved", marks=SAVED_TWO_WAYS, touch=False)
    tick(page, 0, 1)
    page.locator("#pick-more").click()
    sheet = page.locator("dialog.zodal-sheet[open]")
    pinned = sheet.locator('[data-label="saved/pinned"]')
    expect(pinned).to_contain_text("1 of 2 has it")
    page.keyboard.press("Escape")
    page.locator("#pick-more").click()
    assert sheet.locator('[data-label="saved"]').inner_text().startswith("Unsave")
    sheet.locator('[data-label="saved"]').click()
    expect(sheet).to_have_count(0)
    held(served, page, 0, 1, until=[[], []])
    page.locator(".undo-toast button").first.click()
    expect(page.locator("#kept [data-labelled-id]")).to_have_count(2)
    held(served, page, 0, 1, until=[["saved/pinned"], ["saved/follow-up"]])


def test_the_menu_for_several_closes_when_the_list_changes_under_it(served):
    one, two = served(touch=False), served(touch=False)
    tick(one, 0, 1)
    one.locator("#pick-more").click()
    expect(one.locator("dialog.zodal-sheet[open]")).to_have_count(1)
    row(two, 0).locator("button.row").focus()
    two.keyboard.press("e")
    expect(one.locator("dialog.zodal-sheet[open]")).to_have_count(0)
    expect(one.locator(".pick-count")).to_have_text("1 selected")


def test_the_menu_for_several_closes_on_back(served):
    page = served("#lens=inbox", marks={0: entry(["saved"]), 1: entry(["saved"])})
    page.locator('#boxes [data-box="saved"]').tap()
    page.locator("#pick-on").tap()
    page.locator("#pick-all").tap()
    page.locator("#pick-more").tap()
    page.go_back()
    expect(page.locator("dialog.zodal-sheet[open]")).to_have_count(0)
    expect(page.locator("#pickbar")).to_be_hidden()


def test_a_copy_whose_menu_was_closed_leaves_the_selection_alone(served):
    page = served(touch=False)
    tick(page, 0, 1)
    page.locator("#pick-more").click()
    page.locator('dialog.zodal-sheet [data-action="copy-text"]').click()
    page.keyboard.press("Escape")
    page.locator(f'input[data-pick="{ITEM[2]}"]').check()
    page.wait_for_timeout(900)  # past the moment a copy gives the list back
    expect(page.locator(".pick-count")).to_have_text("3 selected")


@pytest.mark.parametrize("ms", [650, 2500])
def test_the_lift_after_a_hold_never_unticks_and_the_next_tap_counts(served, ms):
    page = served()
    hold(page, row(page, 1), ms=ms)
    expect(page.locator(".pick-count")).to_have_text("1 selected")
    page.locator(f'input[data-pick="{ITEM[2]}"]').tap()
    expect(page.locator(".pick-count")).to_have_text("2 selected")


def test_the_keys_work_wherever_the_focus_is_while_ticking(served):
    one, two = served(touch=False), served(touch=False)
    tick(one, 1, 2)
    row(two, 0).locator("button.row").focus()
    two.keyboard.press("e")  # the list is drawn again: the keyboard stays on its box
    expect(one.locator(f'input[data-pick="{ITEM[0]}"]')).to_have_count(0)
    expect(one.locator(f'input[data-pick="{ITEM[2]}"]')).to_be_focused()
    one.locator("#pick-all").focus()
    one.keyboard.press("E")
    expect(one.locator("#pickbar")).to_be_hidden()
    held(served, one, 1, 2, until=[["archive"], ["archive"]])


def test_a_key_held_down_ticks_once(served):
    page = served(touch=False)
    row(page, 0).locator("button.row").focus()
    for _ in range(3):
        page.keyboard.down("x")
    page.keyboard.up("x")
    expect(page.locator(".pick-count")).to_have_text("1 selected")


def test_selecting_closes_the_panel_that_would_cover_the_bar(served):
    page = served(touch=False)
    row(page, 0).locator("button.row").click()
    expect(page.locator("#sheet")).to_be_visible()
    page.locator("#pick-on").click()
    expect(page.locator("#sheet")).to_be_hidden()
    page.locator("#pick-off").click()
    expect(page.locator("#pickbar")).to_be_hidden()
