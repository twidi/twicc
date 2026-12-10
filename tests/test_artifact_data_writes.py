"""Write dispatch on the artifact-serving routes (design 2026-08-05 §3/§4):
``PUT``/``DELETE``/dir-``GET`` gated by the host-set ``X-Twicc-Artifact-Doc``
header, confined to ``<doc dir>/data/`` AND the route's own confinement root.
Exercised end-to-end through Django's ``AsyncClient`` on the standalone route
(the richest matrix), plus the project route and the bookmark route."""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path

import orjson
import pytest
from django.test import AsyncClient
from django.utils import timezone

from tests.path_work_watch import watch_path_work
from twicc import paths
from twicc.core.models import Project, Session, SessionType

pytestmark = pytest.mark.django_db(transaction=True)


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def client(settings):
    settings.TWICC_PASSWORD_HASH = ""
    return AsyncClient()


def _b64(path: str) -> str:
    return base64.urlsafe_b64encode(path.encode()).decode().rstrip("=")


@pytest.fixture
def artifact(tmp_path):
    """A demo artifact under a fake artifacts root: <root>/demo/index.html."""
    root = tmp_path / "artifacts-root"
    doc_dir = root / "demo"
    doc_dir.mkdir(parents=True)
    (doc_dir / "index.html").write_bytes(b"<html><head></head></html>")
    return {"root": root, "doc_dir": doc_dir}


def _url(artifact, rel: str) -> str:
    # doc_dir is absolute (starts with /), so "<b64>{doc_dir}" joins cleanly.
    return f"/api/file-raw/{_b64(str(artifact['root']))}{artifact['doc_dir']}/{rel}"


def _body(resp) -> bytes:
    """Response bytes, joined from the stream of a file response."""
    if not resp.streaming:
        return resp.content
    if not resp.is_async:
        return b"".join(resp.streaming_content)

    async def collect():
        return b"".join([chunk async for chunk in resp.streaming_content])

    return _run(collect())


def _doc(artifact) -> str:
    return f"/api/file-raw/{_b64(str(artifact['root']))}{artifact['doc_dir']}/index.html"


# ── standalone route (/api/file-raw/<root_b64>/…) ─────────────────────────────


def test_put_without_header_is_405(client, artifact):
    resp = _run(client.put(_url(artifact, "data/x.json"), b"{}"))
    assert resp.status_code == 405


def test_put_creates_file(client, artifact):
    resp = _run(client.put(_url(artifact, "data/x.json"), b'{"a":1}',
                           headers={"x-twicc-artifact-doc": _doc(artifact)}))
    assert resp.status_code == 200
    assert orjson.loads(resp.content)["ok"] is True
    assert (artifact["doc_dir"] / "data" / "x.json").read_bytes() == b'{"a":1}'


def test_put_outside_data_is_403(client, artifact):
    resp = _run(client.put(_url(artifact, "index.html"), b"pwned",
                           headers={"x-twicc-artifact-doc": _doc(artifact)}))
    assert resp.status_code == 403
    assert (artifact["doc_dir"] / "index.html").read_bytes() == b"<html><head></head></html>"


def test_put_foreign_prefix_header_is_405(client, artifact, tmp_path):
    # A doc header under ANOTHER root_b64 fails the prefix check → treated as
    # absent (no proof the write comes from a document this route serves).
    other = tmp_path / "elsewhere"
    other.mkdir()
    bad_doc = f"/api/file-raw/{_b64(str(other))}{other}/index.html"
    resp = _run(client.put(_url(artifact, "data/x.json"), b"{}",
                           headers={"x-twicc-artifact-doc": bad_doc}))
    assert resp.status_code == 405


def test_put_doc_outside_root_is_403(client, artifact, tmp_path):
    # SAME route prefix, but the claimed doc lives outside the decoded root:
    # the doc must satisfy the same confinement as the target.
    outside = tmp_path / "outside-root" / "page"
    outside.mkdir(parents=True)
    bad_doc = f"/api/file-raw/{_b64(str(artifact['root']))}{outside}/index.html"
    resp = _run(client.put(_url(artifact, "data/x.json"), b"{}",
                           headers={"x-twicc-artifact-doc": bad_doc}))
    assert resp.status_code == 403


def test_delete_and_404(client, artifact):
    h = {"x-twicc-artifact-doc": _doc(artifact)}
    _run(client.put(_url(artifact, "data/x.json"), b"{}", headers=h))
    assert _run(client.delete(_url(artifact, "data/x.json"), headers=h)).status_code == 200
    assert _run(client.delete(_url(artifact, "data/x.json"), headers=h)).status_code == 404


def test_dir_get_with_header_lists(client, artifact):
    h = {"x-twicc-artifact-doc": _doc(artifact)}
    _run(client.put(_url(artifact, "data/sub/y.json"), b"12345", headers=h))
    resp = _run(client.get(_url(artifact, "data/"), headers=h))
    assert resp.status_code == 200
    assert [f["path"] for f in orjson.loads(resp.content)["files"]] == ["sub/y.json"]


def test_dir_get_with_header_before_first_write_is_empty(client, artifact):
    # data/ does not exist yet → empty listing, not 404 (the artifact probes
    # its store before the first write; design §4).
    resp = _run(client.get(_url(artifact, "data/"),
                           headers={"x-twicc-artifact-doc": _doc(artifact)}))
    assert resp.status_code == 200
    assert orjson.loads(resp.content) == {"files": []}


def test_dir_get_without_header_stays_404(client, artifact):
    (artifact["doc_dir"] / "data").mkdir()
    resp = _run(client.get(_url(artifact, "data/")))
    assert resp.status_code == 404


def test_file_get_unchanged(client, artifact):
    resp = _run(client.get(_url(artifact, "index.html")))
    assert resp.status_code == 200


def test_oversize_put_is_413_with_payload(client, artifact, monkeypatch):
    monkeypatch.setattr("twicc.artifacts.data_store.MAX_DATA_FILE_BYTES", 8)
    resp = _run(client.put(_url(artifact, "data/big"), b"123456789",
                           headers={"x-twicc-artifact-doc": _doc(artifact)}))
    assert resp.status_code == 413
    assert orjson.loads(resp.content)["error"] == "too_large"


# ── project route (/api/projects/<id>/file-raw/…) ────────────────────────────


@pytest.fixture
def project(tmp_path, transactional_db):
    directory = tmp_path / "proj"
    directory.mkdir()
    return Project.objects.create(id="-tmp-ab-data", directory=str(directory))


@pytest.fixture
def session(project):
    now = timezone.now()
    return Session.objects.create(
        id="sess-ab-data", project=project, provider="claude_code",
        file_path="sess-ab-data.jsonl", type=SessionType.SESSION, title="sess-ab-data",
        created_at=now, last_new_content_at=now, user_message_count=1,
    )


def test_project_route_put_creates_file(client, project):
    doc_dir = Path(project.directory) / "widget"
    doc_dir.mkdir(parents=True, exist_ok=True)
    (doc_dir / "index.html").write_bytes(b"<html></html>")
    url = f"/api/projects/{project.id}/file-raw{doc_dir}/data/x.json"
    doc = f"/api/projects/{project.id}/file-raw{doc_dir}/index.html"
    resp = _run(client.put(url, b"{}", headers={"x-twicc-artifact-doc": doc}))
    assert resp.status_code == 200
    assert (doc_dir / "data" / "x.json").read_bytes() == b"{}"


def test_project_route_foreign_project_header_is_405(client, project):
    doc_dir = Path(project.directory) / "widget"
    doc_dir.mkdir(parents=True, exist_ok=True)
    (doc_dir / "index.html").write_bytes(b"<html></html>")
    url = f"/api/projects/{project.id}/file-raw{doc_dir}/data/x.json"
    doc = f"/api/projects/-some-other-project/file-raw{doc_dir}/index.html"
    resp = _run(client.put(url, b"{}", headers={"x-twicc-artifact-doc": doc}))
    assert resp.status_code == 405


# ── bookmark route (/artifacts/<id>/…) ───────────────────────────────────────


@pytest.fixture
def artifacts_root(tmp_path, monkeypatch):
    """Redirect the data dir to a temp path. get_session_artifacts_dir reads from
    get_data_dir, so patching that one function reroutes the whole tree."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(paths, "get_data_dir", lambda: data_dir)
    return data_dir / "artifacts"


@pytest.fixture
def bookmark(session, artifacts_root):
    from twicc.core.models import ArtifactBookmark
    target = artifacts_root / session.id / "demo" / "index.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"<html><head></head></html>")
    return ArtifactBookmark.objects.create(
        session=session, project=session.project,
        relative_path="demo/index.html", name="Demo", scope="all",
    )


def _bm_headers(bookmark):
    return {"x-twicc-artifact-doc": f"/artifacts/{bookmark.id}/__twicc_doc__"}


def test_bookmark_route_put_and_read_back(client, bookmark):
    resp = _run(client.put(f"/artifacts/{bookmark.id}/data/x.json", b'{"a":1}',
                           headers=_bm_headers(bookmark)))
    assert resp.status_code == 200
    resp = _run(client.get(f"/artifacts/{bookmark.id}/data/x.json"))
    assert resp.status_code == 200


def test_bookmark_route_put_without_header_is_405(client, bookmark):
    resp = _run(client.put(f"/artifacts/{bookmark.id}/data/x.json", b"{}"))
    assert resp.status_code == 405


def test_bookmark_route_put_outside_data_is_403(client, bookmark):
    resp = _run(client.put(f"/artifacts/{bookmark.id}/other.txt", b"x",
                           headers=_bm_headers(bookmark)))
    assert resp.status_code == 403


@pytest.mark.parametrize("asset", ["", "__twicc_doc__"])
def test_bookmark_route_put_on_the_document_itself_is_403(client, bookmark, artifacts_root, asset):
    # The bookmarked document is not part of the data store: a write must be
    # refused, never fall through to the (200) serving path.
    resp = _run(client.put(f"/artifacts/{bookmark.id}/{asset}", b"pwned",
                           headers=_bm_headers(bookmark)))
    assert resp.status_code == 403
    doc = artifacts_root / bookmark.session_id / "demo" / "index.html"
    assert doc.read_bytes() == b"<html><head></head></html>"


def test_bookmark_route_dir_get_with_header_lists(client, bookmark):
    _run(client.put(f"/artifacts/{bookmark.id}/data/sub/y.json", b"12345",
                    headers=_bm_headers(bookmark)))
    resp = _run(client.get(f"/artifacts/{bookmark.id}/data/", headers=_bm_headers(bookmark)))
    assert resp.status_code == 200
    assert [f["path"] for f in orjson.loads(resp.content)["files"]] == ["sub/y.json"]


# ── twicc_widgets/ path rule (design 2026-12-09) ─────────────────────────────


def test_remap_widget_data_path():
    from twicc.artifacts.data_store import remap_widget_data_path as r
    assert r("/a/demo/twicc_widgets/data/x.json") == "/a/demo/data/x.json"
    assert r("/a/demo/twicc_widgets/data") == "/a/demo/data"
    assert r("/a/demo/twicc_widgets/sales.html") == "/a/demo/twicc_widgets/sales.html"
    assert r("/a/demo/data/x.json") == "/a/demo/data/x.json"
    assert r("/a/demo/twicc_widgets/database.json") == "/a/demo/twicc_widgets/database.json"


def test_widget_document_dir():
    from twicc.artifacts.data_store import widget_document_dir as d
    assert d("/a/demo/twicc_widgets") == "/a/demo"
    assert d("/a/demo") == "/a/demo"


def test_standalone_widget_doc_writes_the_artifact_data(client, artifact):
    (artifact["doc_dir"] / "twicc_widgets").mkdir()
    root = _b64(str(artifact["root"]))
    doc = f"/api/file-raw/{root}{artifact['doc_dir']}/twicc_widgets/sales.html"
    url = f"/api/file-raw/{root}{artifact['doc_dir']}/twicc_widgets/data/x.json"
    resp = _run(client.put(url, b"{}", headers={"x-twicc-artifact-doc": doc}))
    assert resp.status_code == 200
    assert (artifact["doc_dir"] / "data" / "x.json").read_bytes() == b"{}"
    assert not (artifact["doc_dir"] / "twicc_widgets" / "data").exists()


def test_standalone_plain_get_of_widget_data_reads_the_artifact_data(client, artifact):
    (artifact["doc_dir"] / "data").mkdir()
    (artifact["doc_dir"] / "data" / "y.png").write_bytes(b"png")
    url = f"/api/file-raw/{_b64(str(artifact['root']))}{artifact['doc_dir']}/twicc_widgets/data/y.png"
    resp = _run(client.get(url))
    assert resp.status_code == 200
    assert _body(resp) == b"png"


def test_project_route_widget_doc_writes_the_artifact_data(client, project):
    doc_dir = Path(project.directory) / "widget"
    doc_dir.mkdir(parents=True, exist_ok=True)
    (doc_dir / "index.html").write_bytes(b"<html></html>")
    url = f"/api/projects/{project.id}/file-raw{doc_dir}/twicc_widgets/data/x.json"
    doc = f"/api/projects/{project.id}/file-raw{doc_dir}/twicc_widgets/sales.html"
    resp = _run(client.put(url, b"{}", headers={"x-twicc-artifact-doc": doc}))
    assert resp.status_code == 200
    assert (doc_dir / "data" / "x.json").read_bytes() == b"{}"
    assert not (doc_dir / "twicc_widgets" / "data").exists()


def test_bookmark_route_widget_writes_the_bookmark_data(client, bookmark, artifacts_root):
    headers = {"x-twicc-artifact-doc": f"/artifacts/{bookmark.id}/twicc_widgets/sales.html"}
    resp = _run(client.put(f"/artifacts/{bookmark.id}/twicc_widgets/data/x.json", b"1", headers=headers))
    assert resp.status_code == 200
    assert (artifacts_root / bookmark.session_id / "demo" / "data" / "x.json").read_bytes() == b"1"


def test_bookmark_route_serves_a_sibling_html_document_wrapped(client, bookmark, artifacts_root):
    widget = artifacts_root / bookmark.session_id / "demo" / "twicc_widget.html"
    widget.write_bytes(b"<html><head></head><body>w</body></html>")
    resp = _run(client.get(f"/artifacts/{bookmark.id}/twicc_widget.html", headers={"sec-fetch-dest": "iframe"}))
    assert resp.status_code == 200
    assert "Content-Security-Policy" in resp
    assert b"artifact-broker-shim.js" in resp.content
    raw = _run(client.get(f"/artifacts/{bookmark.id}/twicc_widget.html"))
    assert "Content-Security-Policy" not in raw


def test_bookmark_of_the_widget_file_uses_the_artifact_data(client, session, artifacts_root):
    from twicc.core.models import ArtifactBookmark
    widget = artifacts_root / session.id / "demo" / "twicc_widgets" / "sales.html"
    widget.parent.mkdir(parents=True)
    widget.write_bytes(b"<html><head></head></html>")
    bm = ArtifactBookmark.objects.create(
        session=session, project=session.project,
        relative_path="demo/twicc_widgets/sales.html", name="Sales", scope="all",
    )
    headers = _bm_headers(bm)
    resp = _run(client.put(f"/artifacts/{bm.id}/data/x.json", b"2", headers=headers))
    assert resp.status_code == 200
    assert (artifacts_root / session.id / "demo" / "data" / "x.json").read_bytes() == b"2"
    resp = _run(client.get(f"/artifacts/{bm.id}/data/", headers=headers))
    assert resp.status_code == 200
    assert [f["path"] for f in orjson.loads(resp.content)["files"]] == ["x.json"]


def test_bookmark_at_the_artifacts_root_maps_widget_data(client, session, artifacts_root):
    from twicc.core.models import ArtifactBookmark
    session_dir = artifacts_root / session.id
    session_dir.mkdir(parents=True)
    (session_dir / "index.html").write_bytes(b"<html><head></head></html>")
    bm = ArtifactBookmark.objects.create(
        session=session, project=session.project,
        relative_path="index.html", name="Root", scope="all",
    )
    headers = {"x-twicc-artifact-doc": f"/artifacts/{bm.id}/twicc_widgets/s.html"}
    resp = _run(client.put(f"/artifacts/{bm.id}/twicc_widgets/data/x.json", b"3", headers=headers))
    assert resp.status_code == 200
    assert (session_dir / "data" / "x.json").read_bytes() == b"3"
    assert not (session_dir / "twicc_widgets" / "data").exists()


def test_bookmark_route_widget_writes_nothing_outside_data(client, bookmark):
    headers = {"x-twicc-artifact-doc": f"/artifacts/{bookmark.id}/twicc_widgets/s.html"}
    resp = _run(client.put(f"/artifacts/{bookmark.id}/twicc_widgets/x.json", b"x", headers=headers))
    assert resp.status_code == 403
    resp = _run(client.put(f"/artifacts/{bookmark.id}/other.txt", b"x", headers=headers))
    assert resp.status_code == 403


def test_bookmark_route_widget_data_symlink_escape_stays_closed(client, bookmark, artifacts_root, tmp_path):
    outside = tmp_path / "outside-secret"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"secret")
    (artifacts_root / bookmark.session_id / "demo" / "data").symlink_to(outside, target_is_directory=True)
    resp = _run(client.get(f"/artifacts/{bookmark.id}/data/secret.txt"))
    assert resp.status_code == 404
    resp = _run(client.get(f"/artifacts/{bookmark.id}/twicc_widgets/data/secret.txt"))
    assert resp.status_code == 404


@pytest.mark.parametrize("linked", ["twicc_widgets/data", "twicc_widgets"])
def test_bookmark_route_never_reads_a_real_twicc_widgets_data(client, bookmark, artifacts_root, linked):
    # A symlink INSIDE the artifacts dir: confinement accepts its target, so
    # only a lexical remap keeps <dir>/data as the store (design: a real
    # twicc_widgets/data/ is never read nor written).
    session_dir = artifacts_root / bookmark.session_id
    demo = session_dir / "demo"
    (demo / "data").mkdir()
    (demo / "data" / "x.json").write_bytes(b"artifact")
    sibling = session_dir / "sibling"
    (sibling / "data").mkdir(parents=True)
    (sibling / "data" / "x.json").write_bytes(b"sibling")
    (sibling / "x.json").write_bytes(b"sibling")
    link = demo / linked
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(sibling / "data" if linked.endswith("data") else sibling, target_is_directory=True)
    resp = _run(client.get(f"/artifacts/{bookmark.id}/twicc_widgets/data/x.json"))
    assert resp.status_code == 200
    assert _body(resp) == b"artifact"


# ── event loop: path resolution off the loop, one thread hop ─────────────────


@pytest.mark.parametrize(
    "method, asset, with_header",
    [
        ("get", "", False),  # root: the shell page
        ("get", "__twicc_doc__", False),  # inner document
        ("get", "style.css", False),  # sibling asset
        ("get", "style.css", True),  # file GET from the document: falls through to serving
        ("get", "data/", True),  # data listing
        ("put", "data/x.json", True),  # data write
    ],
)
def test_bookmark_route_resolves_paths_in_one_thread_hop(client, bookmark, artifacts_root, monkeypatch,
                                                         method, asset, with_header):
    (artifacts_root / bookmark.session_id / "demo" / "style.css").write_bytes(b"x")
    calls = watch_path_work(monkeypatch)
    headers = _bm_headers(bookmark) if with_header else {}
    url = f"/artifacts/{bookmark.id}/{asset}"
    resp = _run(client.put(url, b"1", headers=headers) if method == "put" else client.get(url, headers=headers))
    assert resp.status_code == 200
    assert calls == {"hops": 1, "misplaced": []}


def test_bookmark_route_sibling_asset_does_not_resolve_the_bookmark(client, bookmark, artifacts_root, monkeypatch):
    from twicc.core.services import artifact_bookmark_mutation

    (artifacts_root / bookmark.session_id / "demo" / "style.css").write_bytes(b"x")
    resolved = []
    real_confined = artifact_bookmark_mutation.confined_artifact_path

    def confined(session_id, path):
        resolved.append(path)
        return real_confined(session_id, path)

    monkeypatch.setattr(artifact_bookmark_mutation, "confined_artifact_path", confined)
    resp = _run(client.get(f"/artifacts/{bookmark.id}/style.css"))
    assert resp.status_code == 200
    assert resolved == [str(artifacts_root / bookmark.session_id / "demo" / "style.css")]


@pytest.mark.parametrize(
    "method, rel, with_header",
    [
        ("get", "index.html", False),  # plain serving
        ("get", "index.html", True),  # file GET from the document: falls through to serving
        ("get", "data/", True),  # data listing
        ("put", "data/x.json", True),  # data write
    ],
)
def test_standalone_route_resolves_paths_in_one_thread_hop(client, artifact, monkeypatch, method, rel, with_header):
    calls = watch_path_work(monkeypatch)
    headers = {"x-twicc-artifact-doc": _doc(artifact)} if with_header else {}
    url = _url(artifact, rel)
    resp = _run(client.put(url, b"1", headers=headers) if method == "put" else client.get(url, headers=headers))
    assert resp.status_code == 200
    assert calls == {"hops": 1, "misplaced": []}


def test_bookmark_detail_resolves_the_file_off_the_loop(client, bookmark, monkeypatch):
    calls = watch_path_work(monkeypatch)
    resp = _run(client.get(f"/api/artifact-bookmarks/{bookmark.id}/"))
    assert resp.status_code == 200
    assert orjson.loads(resp.content)["available"] is True
    assert calls == {"hops": 1, "misplaced": []}


def test_bookmark_create_resolves_the_file_off_the_loop(client, session, artifacts_root, monkeypatch):
    target = artifacts_root / session.id / "other" / "page.html"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"<html></html>")
    async def passthrough(coro_factory):
        return await coro_factory()

    monkeypatch.setattr("twicc.core.services.artifact_bookmark_mutation.run_under_db_write_lock", passthrough)
    calls = watch_path_work(monkeypatch)
    body = orjson.dumps({"session_id": session.id, "relative_path": "other/page.html", "name": "P", "scope": "all"})
    resp = _run(client.post("/api/artifact-bookmarks/", body, content_type="application/json"))
    assert resp.status_code == 201
    assert calls == {"hops": 1, "misplaced": []}


# ── a symlink alias never reaches a real twicc_widgets/data/ folder ──────────


def test_is_in_real_widget_data_dir():
    from twicc.artifacts.data_store import is_in_real_widget_data_dir as inside
    assert inside("/a/demo/twicc_widgets/data")
    assert inside("/a/demo/twicc_widgets/data/x.json")
    assert inside("/a/demo/data/twicc_widgets/data/x.json")
    assert not inside("/a/demo/data/x.json")
    assert not inside("/a/demo/twicc_widgets/sales.html")
    assert not inside("/a/demo/twicc_widgets/database.json")
    assert not inside("/a/demo/twicc_widgets/data2/x.json")
    assert not inside("/a/demo/my_twicc_widgets/data/x.json")
    # Case-insensitive: realpath keeps the request's case on a case-insensitive filesystem.
    assert inside("/a/demo/TWICC_WIDGETS/data/x.json")
    assert inside("/a/demo/Twicc_Widgets/DATA")
    assert not inside("/a/demo/TWICC_WIDGETS/Database.json")


def _alias_to_real_widget_data(doc_dir: Path) -> Path:
    """``<doc_dir>/sub -> <doc_dir>/twicc_widgets``, with a real
    ``twicc_widgets/data/x.json``. Returns that real file."""
    real = doc_dir / "twicc_widgets" / "data" / "x.json"
    real.parent.mkdir(parents=True)
    real.write_bytes(b"real")
    (doc_dir / "sub").symlink_to(doc_dir / "twicc_widgets", target_is_directory=True)
    return real


@pytest.mark.parametrize("rel, with_header", [
    ("sub/data/x.json", False),
    ("sub/data/x.json", True),
    ("sub/data", True),  # data listing
])
def test_bookmark_route_alias_never_reads_a_real_twicc_widgets_data(client, bookmark, artifacts_root, rel,
                                                                     with_header):
    _alias_to_real_widget_data(artifacts_root / bookmark.session_id / "demo")
    headers = _bm_headers(bookmark) if with_header else {}
    resp = _run(client.get(f"/artifacts/{bookmark.id}/{rel}", headers=headers))
    assert resp.status_code == 404


def test_bookmark_route_alias_never_writes_a_real_twicc_widgets_data(client, bookmark, artifacts_root):
    real = _alias_to_real_widget_data(artifacts_root / bookmark.session_id / "demo")
    headers = {"x-twicc-artifact-doc": f"/artifacts/{bookmark.id}/sub/w.html"}
    resp = _run(client.put(f"/artifacts/{bookmark.id}/sub/data/x.json", b"pwned", headers=headers))
    assert resp.status_code == 403
    assert orjson.loads(resp.content)["error"] == "outside_root"
    assert real.read_bytes() == b"real"


def test_standalone_route_alias_never_reaches_a_real_twicc_widgets_data(client, artifact):
    real = _alias_to_real_widget_data(artifact["doc_dir"])
    resp = _run(client.get(_url(artifact, "sub/data/x.json")))
    assert resp.status_code == 404
    resp = _run(client.get(_url(artifact, "sub/data/x.json") + "?download=1"))
    assert resp.status_code == 404
    doc = _url(artifact, "sub/w.html")
    resp = _run(client.put(_url(artifact, "sub/data/x.json"), b"pwned", headers={"x-twicc-artifact-doc": doc}))
    assert resp.status_code == 404
    resp = _run(client.get(_url(artifact, "sub/data"), headers={"x-twicc-artifact-doc": doc}))
    assert resp.status_code == 404
    assert real.read_bytes() == b"real"


def test_project_route_alias_never_reaches_a_real_twicc_widgets_data(client, project):
    doc_dir = Path(project.directory) / "widget"
    doc_dir.mkdir()
    real = _alias_to_real_widget_data(doc_dir)
    base = f"/api/projects/{project.id}/file-raw{doc_dir}"
    resp = _run(client.get(f"{base}/sub/data/x.json"))
    assert resp.status_code == 404
    resp = _run(client.get(f"{base}/sub/data/x.json?download=1"))
    assert resp.status_code == 404
    headers = {"x-twicc-artifact-doc": f"{base}/sub/w.html"}
    resp = _run(client.put(f"{base}/sub/data/x.json", b"pwned", headers=headers))
    assert resp.status_code == 403
    assert orjson.loads(resp.content)["error"] == "outside_data"
    resp = _run(client.get(f"{base}/sub/data", headers=headers))
    assert resp.status_code == 404
    assert real.read_bytes() == b"real"


@pytest.mark.parametrize("method", ["get", "put"])
def test_standalone_route_never_reaches_a_case_alias_of_twicc_widgets_data(client, artifact, method):
    # On a case-insensitive filesystem ``TWICC_WIDGETS/data`` IS the real
    # ``twicc_widgets/data``. On Linux a distinct folder with that name stands
    # for it: it is refused too (accepted).
    real = artifact["doc_dir"] / "TWICC_WIDGETS" / "data" / "x.json"
    real.parent.mkdir(parents=True)
    real.write_bytes(b"real")
    url = _url(artifact, "TWICC_WIDGETS/data/x.json")
    if method == "get":
        resp = _run(client.get(url))
    else:
        doc = _url(artifact, "TWICC_WIDGETS/w.html")
        resp = _run(client.put(url, b"pwned", headers={"x-twicc-artifact-doc": doc}))
    assert resp.status_code == 404
    assert real.read_bytes() == b"real"
