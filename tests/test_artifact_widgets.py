"""Widget discovery of a bookmarked HTML artifact (design 2026-12-09): head
parsing for the name and the ``<meta name="twicc-widget">`` size hints, the
file convention, and the batched ``/api/artifact-bookmarks/widgets/`` endpoint."""

from __future__ import annotations

import asyncio
import os

import orjson
import pytest
from django.test import AsyncClient
from django.utils import timezone

from twicc import paths
from twicc.artifacts.widgets import discover_widgets, parse_widget_head
from twicc.core.models import Project, Session, SessionType

pytestmark = pytest.mark.django_db(transaction=True)


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def client(settings):
    settings.TWICC_PASSWORD_HASH = ""
    return AsyncClient()


@pytest.fixture
def project(tmp_path, transactional_db):
    directory = tmp_path / "proj"
    directory.mkdir()
    return Project.objects.create(id="-tmp-ab-widgets", directory=str(directory))


@pytest.fixture
def session(project):
    now = timezone.now()
    return Session.objects.create(
        id="sess-ab-widgets", project=project, provider="claude_code",
        file_path="sess-ab-widgets.jsonl", type=SessionType.SESSION, title="sess-ab-widgets",
        created_at=now, last_new_content_at=now, user_message_count=1,
    )


@pytest.fixture
def artifacts_root(tmp_path, monkeypatch):
    """Redirect the data dir to a temp path (get_session_artifacts_dir reads get_data_dir)."""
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


def test_parse_head_reads_title_and_meta():
    html = b'<html><head><title> Sales </title><meta name="twicc-widget" content="span=2; height=small"></head></html>'
    assert parse_widget_head(html) == ("Sales", 2, "small")


def test_parse_head_invalid_values_are_none():
    html = b'<head><meta name="twicc-widget" content="span=9; height=huge"></head>'
    assert parse_widget_head(html) == (None, None, None)


def test_parse_head_full_span_and_normal_height():
    html = b'<meta name="twicc-widget" content="height=normal;span=full">'
    assert parse_widget_head(html) == (None, "full", "normal")


def test_parse_head_reads_a_meta_after_link_style_and_script():
    html = (
        b'<head><link rel="stylesheet" href="a.css"><style>p { color: red; }</style>'
        b'<script>const x = "<div>";</script>'
        b'<meta name="twicc-widget" content="span=3; height=small"></head>'
    )
    assert parse_widget_head(html) == (None, 3, "small")


def test_parse_head_reads_title_and_meta_after_a_template():
    html = (
        b"<head><template><div><p>row</p></div></template>"
        b'<title>Sales</title><meta name="twicc-widget" content="span=2"></head><body><div></div></body>'
    )
    assert parse_widget_head(html) == ("Sales", 2, None)


def test_parse_head_ignores_title_and_meta_inside_a_template():
    html = (
        b'<head><template><title>Inner</title><meta name="twicc-widget" content="span=3">'
        b"<template><div></div></template><div></div></template>"
        b'<title>Outer</title></head><body><meta name="twicc-widget" content="span=1"></body>'
    )
    assert parse_widget_head(html) == ("Outer", None, None)


def test_discover_lists_both_forms_sorted(tmp_path):
    (tmp_path / "index.html").write_bytes(b"<title>App</title>")
    (tmp_path / "twicc_widget.html").write_bytes(b"<p>no title</p>")
    (tmp_path / "twicc_widgets").mkdir()
    (tmp_path / "twicc_widgets" / "b.html").write_bytes(b"<title>Bee</title>")
    (tmp_path / "twicc_widgets" / "a.html").write_bytes(b"")
    (tmp_path / "twicc_widgets" / "notes.txt").write_bytes(b"")
    (tmp_path / "twicc_widgets" / "sub").mkdir()
    (tmp_path / "twicc_widgets" / "sub" / "c.html").write_bytes(b"")
    result = discover_widgets(str(tmp_path / "index.html"), "My app")
    assert [(w.path, w.name) for w in result] == [
        ("twicc_widget.html", "My app"),
        ("twicc_widgets/a.html", "a"),
        ("twicc_widgets/b.html", "Bee"),
    ]


def test_discover_excludes_the_bookmarked_file_and_non_html(tmp_path):
    (tmp_path / "twicc_widget.html").write_bytes(b"")
    assert discover_widgets(str(tmp_path / "twicc_widget.html"), "x") == []
    (tmp_path / "doc.pdf").write_bytes(b"")
    assert discover_widgets(str(tmp_path / "doc.pdf"), "x") == []


def test_discover_excludes_the_bookmarked_file_under_another_name(tmp_path):
    # A case-insensitive filesystem (macOS default) sees ``TWICC_WIDGET.html``
    # and ``twicc_widget.html`` as one file: a hard link stands for it here.
    (tmp_path / "twicc_widget.html").write_bytes(b"<title>W</title>")
    os.link(tmp_path / "twicc_widget.html", tmp_path / "TWICC_WIDGET.html")
    assert discover_widgets(str(tmp_path / "TWICC_WIDGET.html"), "x") == []


def test_discover_ignores_a_body_title(tmp_path):
    # No ``<body>`` tag and no head ``<title>``: an ``<svg><title>`` in the body is not the name.
    (tmp_path / "index.html").write_bytes(b"")
    (tmp_path / "twicc_widgets").mkdir()
    (tmp_path / "twicc_widgets" / "probe.html").write_bytes(b"<div>hi</div><svg><title>Tip</title></svg>")
    assert [w.name for w in discover_widgets(str(tmp_path / "index.html"), "x")] == ["probe"]


@pytest.mark.parametrize("link", ["twicc_widget.html", "twicc_widgets/a.html", "twicc_widgets"])
def test_discover_does_not_follow_symlinks(tmp_path, link):
    outside = tmp_path / "outside"
    (outside / "twicc_widgets").mkdir(parents=True)
    (outside / "a.html").write_bytes(b"")
    (outside / "twicc_widgets" / "a.html").write_bytes(b"")
    doc_dir = tmp_path / "doc"
    (doc_dir / "twicc_widgets").mkdir(parents=True)
    (doc_dir / "index.html").write_bytes(b"")
    if link == "twicc_widgets":
        (doc_dir / "twicc_widgets").rmdir()
        (doc_dir / link).symlink_to(outside / "twicc_widgets")
    else:
        (doc_dir / link).symlink_to(outside / "a.html")
    assert discover_widgets(str(doc_dir / "index.html"), "x") == []


def test_endpoint_returns_widgets_per_bookmark(client, bookmark, artifacts_root):
    (artifacts_root / bookmark.session_id / "demo" / "twicc_widget.html").write_bytes(b"<title>W</title>")
    resp = _run(client.get(f"/api/artifact-bookmarks/widgets/?ids={bookmark.id},999999"))
    assert resp.status_code == 200
    assert orjson.loads(resp.content) == {"widgets": {str(bookmark.id): [
        {"path": "twicc_widget.html", "name": "W", "span": None, "height": None}]}}


def test_endpoint_rejects_bad_ids(client):
    assert _run(client.get("/api/artifact-bookmarks/widgets/?ids=a")).status_code == 400
    ids = ",".join(str(i) for i in range(1, 202))
    assert _run(client.get(f"/api/artifact-bookmarks/widgets/?ids={ids}")).status_code == 400
    # Above the SQLite INTEGER range: a 400, not an overflow in the query.
    assert _run(client.get(f"/api/artifact-bookmarks/widgets/?ids={2**63}")).status_code == 400
