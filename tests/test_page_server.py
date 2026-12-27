"""The crow's nest page server (``crowsnest.page_server.mk_app``): routes, store write rules, headers."""

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi import HTTPException
from fastapi.testclient import TestClient

from crowsnest.page_server import ID_RE, SESSION_PAGE_HEADERS, mk_app

JSON = {"content-type": "application/json"}


@pytest.fixture
def root(tmp_path):
    (tmp_path / "hosts" / "twb").mkdir(parents=True)
    (tmp_path / "sessions").mkdir()
    (tmp_path / "index.html").write_text("<p>mac</p>")
    (tmp_path / "hosts" / "twb" / "index.html").write_text("<p>twb</p>")
    (tmp_path / "sessions" / "abc-1.html").write_text("<p>s</p>")
    return tmp_path


@pytest.fixture
def client(root, monkeypatch):
    for name in ("PAGE", "STORE", "HOSTS", "SESSIONS", "LOGS", "LEGACY_HOST"):
        monkeypatch.delenv(f"CROWSNEST_{name}", raising=False)
    return TestClient(mk_app(root=root))


def test_pages_per_host_and_no_store(client):
    r = client.get("/page")
    assert (r.status_code, r.text, r.headers["cache-control"]) == (
        200,
        "<p>mac</p>",
        "no-store",
    )
    assert client.get("/hosts/twb/page").text == "<p>twb</p>"
    assert client.get("/hosts/nohost/page").status_code == 404
    assert client.get("/hosts/Bad_Host/page").status_code == 400
    assert "No map yet" in client.get("/relations").text


def test_hosts_lists_legacy_first(client):
    hosts = client.get("/hosts").json()["hosts"]
    assert [h["host"] for h in hosts] == ["mac", "twb"]
    assert hosts[1]["base"] == "/hosts/twb"


def test_web_may_write_only_attention_put_and_intents_post(client):
    assert (
        client.put("/docs/attention/k", content='{"a":1}', headers=JSON).status_code
        == 200
    )
    assert client.get("/docs/attention/k").json() == {"id": "k", "data": {"a": 1}}
    for c in ("live", "console", "intents"):
        assert client.put(f"/docs/{c}/k", content="{}", headers=JSON).status_code == 403
    for c in ("attention", "live", "console"):
        assert client.post(f"/docs/{c}", content="{}", headers=JSON).status_code == 403
    assert client.put("/docs/nope/k", content="{}", headers=JSON).status_code == 404
    new = client.post("/docs/intents", content='{"q":1}', headers=JSON)
    assert new.status_code == 200 and len(client.get("/docs/intents").json()["docs"]) == 1


def test_per_host_store_is_separate(client):
    client.put("/hosts/twb/docs/attention/k", content="{}", headers=JSON)
    assert client.get("/docs/attention").json()["docs"] == []
    assert (
        client.put(
            "/hosts/nohost/docs/attention/k", content="{}", headers=JSON
        ).status_code
        == 404
    )


@pytest.mark.parametrize(
    "body, status", [("notjson", 400), ("[1]", 400), ("x" * 70000, 413)]
)
def test_bodies_must_be_small_json_objects(client, body, status):
    assert client.post("/docs/intents", content=body, headers=JSON).status_code == status


def test_ids_cannot_leave_the_collection(client):
    for bad in ("..", ".", "a/b", "", "x" * 201):
        assert not ID_RE.match(bad), bad
    assert client.get("/docs/attention/bad%20id").status_code == 400
    assert client.put(
        "/docs/attention/a%2Fb", content="{}", headers=JSON
    ).status_code in (400, 404)


def test_collection_cap_and_limits_are_keywords(root):
    c = TestClient(mk_app(root=root, max_docs_per_collection=1, max_body_bytes=10))
    assert c.post("/docs/intents", content='{"a":1}', headers=JSON).status_code == 200
    assert c.post("/docs/intents", content="{}", headers=JSON).status_code == 507
    assert (
        c.put(
            "/docs/attention/k", content='{"long":"xxxxxxxx"}', headers=JSON
        ).status_code
        == 413
    )


def _put(client, item, data, **headers):
    names = {k.replace("_", "-"): v for k, v in headers.items()}
    return client.put(f"/docs/attention/{item}", json=data, headers=names).status_code


def test_a_write_over_a_document_that_changed_is_refused(client, root):
    """#625: two pages that read the same document cannot write over each other."""
    assert _put(client, "k", {"n": 0}, if_none_match="*") == 200
    assert _put(client, "k", {"n": 9}, if_none_match="*") == 412  # it is there by now
    read = client.get("/docs/attention/k").headers["x-doc-version"]
    assert _put(client, "k", {"n": 1}, if_match=f'"{read}"') == 200
    assert _put(client, "k", {"n": 2}, if_match=f'"{read}"') == 412
    assert client.get("/docs/attention/k").json()["data"] == {"n": 1}
    assert _put(client, "gone", {"n": 1}, if_match=f'"{read}"') == 412
    assert _put(client, "k", {"n": 3}) == 200  # a page made before this asks for nothing
    (root / "db" / "attention" / "k.json").write_text("not json")
    assert client.get("/docs/attention/k").status_code == 404
    assert _put(client, "k", {"n": 4}, if_none_match="*") == 200  # unreadable is none


def test_a_full_store_makes_room_from_documents_that_hold_nothing(root):
    client = TestClient(mk_app(root=root, max_docs_per_collection=3))

    def labels(ids, at, **more):
        ext = {"labels": {"ids": ids, "at": at}}
        return {"id": "x", "updated_at": "1970-01-01T00:00:00.000Z", "ext": ext, **more}

    old, now = "2020-01-01T00:00:00.000Z", "2999-01-01T00:00:00.000Z"
    assert _put(client, "emptied", labels([], old)) == 200
    assert _put(client, "just-emptied", labels([], now)) == 200
    assert _put(client, "labelled", labels(["saved"], old)) == 200
    assert _put(client, "new", {"state": "done"}) == 200  # took the place of `emptied`
    left = {d["id"] for d in client.get("/docs/attention").json()["docs"]}
    assert left == {"just-emptied", "labelled", "new"}
    assert _put(client, "another", {"state": "done"}) == 507
    assert _put(client, "new", {"state": "active"}) == 200  # one already there still fits


def test_session_pages_carry_strict_headers_on_every_answer(client, root):
    (root / "sessions" / "link.html").symlink_to(root / "index.html")
    ok = client.get("/sessions/abc-1.html")
    assert ok.status_code == 200
    for url in (
        "/sessions/abc-1.html",
        "/sessions/nope.html",
        "/sessions/link.html",
        "/sessions/a.txt",
    ):
        r = client.get(url)
        assert {k: r.headers[k] for k in SESSION_PAGE_HEADERS} == SESSION_PAGE_HEADERS, (
            url
        )
    assert client.get("/sessions/nope.html").status_code == 404
    assert client.get("/sessions/link.html").status_code == 404  # no symlinks
    assert "script-src" not in SESSION_PAGE_HEADERS["Content-Security-Policy"]


def test_a_log_is_served_by_its_name_alone(client, root):
    logs = root / "logs"
    logs.mkdir()
    for name in ("log-ab-1.json", "log-ab-1.2026-01-02.json", "notes.json"):
        (logs / name).write_text('{"v":1}')
    (logs / "log-link.json").symlink_to(root / "index.html")
    for name in ("log-ab-1.json", "log-ab-1.2026-01-02.json"):
        r = client.get(f"/logs/{name}")
        assert (r.status_code, r.json()) == (200, {"v": 1})
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["x-content-type-options"] == "nosniff"
    for name in ("notes.json", "log-link.json", "log-gone.json", "log-..%2Fx.json"):
        assert client.get(f"/logs/{name}").status_code == 404


def test_env_and_keywords_choose_directories(root, tmp_path, monkeypatch):
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "index.html").write_text("<p>env</p>")
    monkeypatch.setenv("CROWSNEST_PAGE", str(other / "index.html"))
    assert TestClient(mk_app(root=root)).get("/page").text == "<p>env</p>"
    assert (
        TestClient(mk_app(root=root, page=root / "index.html")).get("/page").text
        == "<p>mac</p>"
    )


def test_auth_hook_guards_every_route(root):
    def deny():
        raise HTTPException(401, "no")

    c = TestClient(mk_app(root=root, auth=deny))
    assert [
        c.get(u).status_code
        for u in ("/health", "/page", "/sessions/abc-1.html", "/logs/log-a.json")
    ] == [401] * 4
    ok = TestClient(mk_app(root=root, auth=lambda: None))
    assert ok.get("/health").json() == {"ok": True}


def test_the_shell_ships_with_the_package():
    from importlib.resources import files

    shell = files("crowsnest") / "data" / "page_shell"
    for name in ("index.html", "all/index.html"):
        assert "/api/crowsnest" in (shell / name).read_text(encoding="utf-8"), name


# --- coverage lane: the stamp and the per-host routes the Mac's courier feeds ---------


def test_the_stamp_says_when_each_hosts_page_was_pushed(client, root):
    assert client.get("/stamp").json()["pushed_at"].endswith("+00:00")
    assert client.get("/hosts/twb/stamp").json()["pushed_at"].endswith("+00:00")
    assert client.get("/hosts/nohost/stamp").status_code == 404  # no such host


def test_a_hosts_relations_map_and_its_documents_are_served_apart(client, root):
    assert "No map yet" in client.get("/hosts/twb/relations").text  # nothing pushed yet
    (root / "hosts" / "twb" / "relations.html").write_text("<p>map</p>")
    assert client.get("/hosts/twb/relations").text == "<p>map</p>"
    assert client.get("/hosts/nohost/relations").status_code == 404
    assert (
        client.put(
            "/hosts/twb/docs/attention/k", content='{"a": 1}', headers=JSON
        ).status_code
        == 200
    )
    assert client.get("/hosts/twb/docs/attention/k").json() == {
        "id": "k",
        "data": {"a": 1},
    }
    assert [d["id"] for d in client.get("/hosts/twb/docs/attention").json()["docs"]] == [
        "k"
    ]
    assert (
        client.get("/docs/attention/k").status_code == 404
    )  # the legacy host's store is its own
    assert client.get("/hosts/twb/docs/attention/missing").status_code == 404
    new = client.post("/hosts/twb/docs/intents", content='{"q": 1}', headers=JSON)
    assert new.status_code == 200
    assert (
        client.put("/hosts/twb/docs/live/k", content="{}", headers=JSON).status_code
        == 403
    )


def test_an_unreadable_document_is_not_found(client, root):
    client.put("/docs/attention/k", content="{}", headers=JSON)
    (root / "db" / "attention" / "k.json").write_text("not json")
    assert client.get("/docs/attention/k").status_code == 404
    (root / "db" / "attention" / "k.json").write_text("[1]")  # JSON, but not an object
    assert client.get("/docs/attention/k").status_code == 404
