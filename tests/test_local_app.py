"""The local app (#582): its routes, manifest and icons, and its loopback-only bind."""

import struct

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

from crowsnest import local_app
from crowsnest.__main__ import main

PAGE = "<!doctype html><html><head><title>{}</title></head><body>{}</body></html>"


def stub_annals():
    """Like annals' own app: its routes carry its base path."""
    app = FastAPI()

    @app.get("/annals/")
    def home():
        return PlainTextResponse("annals home")

    @app.get("/annals/d/{doc}")
    def doc(doc: str):
        return PlainTextResponse(f"annals doc {doc}")

    return app


def at_once(work):
    work()


def client(**kw):
    kw.setdefault("relations", lambda: PAGE.format("relations", "the map"))
    kw.setdefault("loops", lambda: PAGE.format("loops", "the loops"))
    kw.setdefault("annals", stub_annals())
    kw.setdefault("start", at_once)
    return TestClient(local_app.mk_app(**kw))


def test_each_route_serves_its_tool_s_page_with_the_manifest_in_its_head():
    c = client()
    root = c.get("/")
    assert root.status_code == 200 and "the map" in root.text
    head = root.text[: root.text.index("</head>")]
    assert '<link rel="manifest" href="/manifest.webmanifest">' in head
    loops = c.get("/loops/")
    assert "the loops" in loops.text and 'rel="manifest"' in loops.text
    assert c.get("/annals/").text == "annals home"
    assert c.get("/annals/d/x1").text == "annals doc x1"  # mounted, not copied


def test_the_manifest_and_its_icons_make_it_installable():
    c = client()
    got = c.get("/manifest.webmanifest")
    assert got.headers["content-type"].startswith("application/manifest+json")
    doc = got.json()
    assert doc["start_url"] == "/" and doc["display"] == "standalone"
    for icon in doc["icons"]:
        served = c.get(icon["src"])
        assert served.status_code == 200
        assert served.headers["content-type"] == icon["type"]
        if icon["type"] == "image/png":
            body = served.content
            assert body[:8] == local_app.PNG_SIGNATURE
            width, height = struct.unpack(">II", body[16:24])
            assert f"{width}x{height}" == icon["sizes"]


def test_pages_are_made_per_request_and_loops_are_kept_a_while():
    made = {"relations": 0, "loops": 0}
    now = [0.0]

    def relations():
        made["relations"] += 1
        return PAGE.format("r", f"made {made['relations']}")

    def loops():
        made["loops"] += 1
        return PAGE.format("l", f"made {made['loops']}")

    c = client(relations=relations, loops=loops, loops_cache_s=60, clock=lambda: now[0])
    assert "made 1" in c.get("/").text and "made 2" in c.get("/").text  # live
    assert "made 1" in c.get("/loops/").text
    now[0] = 59
    assert "made 1" in c.get("/loops/").text  # kept: it asks GitHub
    now[0] = 61
    assert "made 2" in c.get("/loops/").text


def test_a_page_that_fails_or_a_tool_not_installed_answers_its_route_alone():
    def broken():
        raise RuntimeError("gh is not signed in")

    def absent():
        raise ImportError("No module named 'openloops'")

    c = client(relations=broken, loops=absent, annals=False)
    root = c.get("/")
    assert root.status_code == 500 and "gh is not signed in" in root.text
    loops = c.get("/loops/")
    assert loops.status_code == 503 and "pip install openloops" in loops.text
    annals = c.get("/annals/")
    assert annals.status_code == 503 and "pip install annals" in annals.text
    assert c.get("/manifest.webmanifest").status_code == 200  # the rest still serves


def test_a_page_s_error_is_escaped():
    def broken():
        raise RuntimeError("<script>x</script>")

    got = client(relations=broken).get("/")
    assert "<script>x" not in got.text and "&lt;script&gt;x" in got.text


def test_it_binds_to_loopback_by_default_and_refuses_another_address_unless_meant():
    ran = []

    def run(app, **kw):
        ran.append(kw)

    local_app.serve(app=FastAPI(), run=run)
    assert ran[-1]["host"] == "127.0.0.1"
    for host in ("0.0.0.0", "192.168.1.5", "example.org", "::"):
        with pytest.raises(ValueError, match="loopback only"):
            local_app.serve(host=host, app=FastAPI(), run=run)
    assert len(ran) == 1
    local_app.serve(host="0.0.0.0", beyond_loopback=True, app=FastAPI(), run=run)
    assert ran[-1]["host"] == "0.0.0.0"
    assert local_app.check_host("127.0.0.2") == "127.0.0.2"


def test_the_cli_refuses_a_non_loopback_host_before_serving(monkeypatch, capsys):
    served = []
    monkeypatch.setattr(local_app, "serve", lambda **kw: served.append(kw))
    with pytest.raises(SystemExit) as stopped:
        main(["serve", "--host", "0.0.0.0"])
    assert stopped.value.code != 0 and not served
    assert "loopback only" in capsys.readouterr().err
    main(["serve", "--port", "9001"])
    assert served == [{"host": "127.0.0.1", "port": 9001, "beyond_loopback": False}]
    assert "http://127.0.0.1:9001/" in capsys.readouterr().out


def test_a_slow_page_never_holds_a_request_a_stale_copy_is_served_meanwhile():
    """#582's open question: the dashboard took 56 s to make, per request."""
    pending, now, made = [], [0.0], []

    def loops():
        made.append(1)
        return PAGE.format("l", f"made {len(made)}")

    c = client(loops=loops, start=pending.append, loops_wait_s=0, clock=lambda: now[0])
    first = c.get("/loops/")
    assert first.status_code == 202 and 'http-equiv="refresh"' in first.text
    assert len(pending) == 1
    c.get("/loops/")
    assert len(pending) == 1  # one at a time
    pending.pop()()
    assert "made 1" in c.get("/loops/").text
    now[0] = 61
    assert "made 1" in c.get("/loops/").text  # stale, served at once
    assert len(pending) == 1
    pending.pop()()
    assert "made 2" in c.get("/loops/").text


def test_a_slow_page_that_fails_says_so_once_and_is_tried_again():
    pending, tries = [], []

    def loops():
        tries.append(1)
        raise RuntimeError("gh: not signed in")

    c = client(loops=loops, start=pending.append, loops_wait_s=0)
    c.get("/loops/")
    pending.pop()()
    failed = c.get("/loops/")
    assert failed.status_code == 500 and "not signed in" in failed.text
    assert c.get("/loops/").status_code == 202 and len(pending) == 1  # tried again


def test_the_real_annals_app_mounts_without_a_redirect_loop(tmp_path):
    api = pytest.importorskip("annals.api")
    app = api.mk_app(data_dir=tmp_path, base_path="/annals", links=[])
    c = client(annals=app)
    got = c.get("/annals/")
    assert got.status_code == 200 and "<html" in got.text.lower()
    assert c.get("/annals", follow_redirects=False).headers["location"] == "/annals/"
    assert "the map" in c.get("/").text  # this app's root, not annals' redirect
