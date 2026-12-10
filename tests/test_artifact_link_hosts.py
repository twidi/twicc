# ruff: noqa: F401, F811 -- pytest fixtures imported from sibling test modules
"""Link-opening consent lists (design docs/plans/2026-12-10-artifact-link-opening-design.md).

The link lists are separate from the network lists: a link write never touches
allowed_hosts / denied_hosts, and the public link check reads only the link list.
"""
import asyncio

import orjson
import pytest
from django.test import AsyncClient

from tests import test_inline_artifact_public_routes
from tests.test_artifact_bookmarks import _passthrough_db_write_lock, client, project, session
from tests.test_inline_artifact_public_routes import request
from tests.test_share_public_routes import artifact_share
from twicc.core.models import ArtifactBookmark, PinMode
from twicc.core.serializers import serialize_artifact_bookmark

public_case = test_inline_artifact_public_routes.public_case

NETWORK = {"https://example.com:443": {"kind": "public"}}


def _run(coro):
    return asyncio.run(coro)


def _bookmark(session, project, **fields):
    return ArtifactBookmark.objects.create(
        session=session, project=project, relative_path="l.html", name="L", scope=PinMode.PROJECT, **fields,
    )


def _call(client, method, bookmark, suffix, body):
    return _run(getattr(client, method)(
        f"/api/artifact-bookmarks/{bookmark.id}/{suffix}/",
        data=orjson.dumps(body), content_type="application/json",
    ))


def test_allow_then_deny_moves_the_host_and_leaves_network_lists_alone(client, session, project):
    bm = _bookmark(session, project, allowed_hosts=NETWORK, denied_hosts={"https://bad.example:443": {"kind": "public"}})
    res = _call(client, "post", bm, "link-allowed-hosts", {"url": "https://example.com/a/b?c"})
    assert res.status_code == 200
    payload = orjson.loads(res.content)
    assert payload["link_allowed_hosts"] == {"https://example.com:443": {}}
    assert payload["link_denied_hosts"] == {}

    res = _call(client, "post", bm, "link-denied-hosts", {"url": "https://example.com/"})
    assert res.status_code == 200
    bm.refresh_from_db()
    assert bm.link_allowed_hosts == {}
    assert bm.link_denied_hosts == {"https://example.com:443": {}}
    # The network lists keep their meaning: untouched by link writes.
    assert bm.allowed_hosts == NETWORK
    assert bm.denied_hosts == {"https://bad.example:443": {"kind": "public"}}


def test_delete_removes_from_its_own_list_only(client, session, project):
    bm = _bookmark(session, project, link_denied_hosts={"https://example.com:443": {}})
    res = _call(client, "delete", bm, "link-allowed-hosts", {"url": "https://example.com/"})
    assert res.status_code == 200
    bm.refresh_from_db()
    assert bm.link_denied_hosts == {"https://example.com:443": {}}
    res = _call(client, "delete", bm, "link-denied-hosts", {"url": "https://example.com/"})
    assert res.status_code == 200
    bm.refresh_from_db()
    assert bm.link_denied_hosts == {}


@pytest.mark.parametrize("body", [{"url": "javascript:alert(1)"}, {"url": "http://[::1"}, ["x"], {}])
def test_bad_bodies_are_rejected(client, session, project, body):
    bm = _bookmark(session, project)
    assert _call(client, "post", bm, "link-allowed-hosts", body).status_code == 400
    bm.refresh_from_db()
    assert bm.link_allowed_hosts == {}


def test_serializer_and_owner_shell_carry_the_link_lists(session, project):
    from twicc.artifacts.broker_html import artifact_shell_response
    bm = _bookmark(session, project, link_allowed_hosts={"https://a.x:443": {}}, link_denied_hosts={"https://b.x:443": {}})
    data = serialize_artifact_bookmark(bm)
    assert data["link_allowed_hosts"] == {"https://a.x:443": {}}
    assert data["link_denied_hosts"] == {"https://b.x:443": {}}
    html = artifact_shell_response(bookmark_id=bm.id, allowed_hosts={}, link_allowed_hosts=bm.link_allowed_hosts,
                                   link_denied_hosts=bm.link_denied_hosts).content
    assert b'"linkAllowedHosts":{"https://a.x:443":{}}' in html
    assert b'"linkDeniedHosts":{"https://b.x:443":{}}' in html


def _check(share, body):
    return _run(AsyncClient().post(f"/share/{share.token}/api/link-check/", data=orjson.dumps(body),
                                   content_type="application/json"))


def test_artifact_share_link_check_reads_only_the_link_list(artifact_share):
    bookmark = artifact_share.artifact_bookmark
    bookmark.allowed_hosts = NETWORK  # a network grant never allows a link
    bookmark.link_allowed_hosts = {"https://github.com:443": {}}
    bookmark.save(update_fields=["allowed_hosts", "link_allowed_hosts"])
    assert orjson.loads(_check(artifact_share, {"url": "https://github.com/x/y"}).content) == {"allowed": True}
    assert orjson.loads(_check(artifact_share, {"url": "https://example.com/"}).content) == {"allowed": False}
    assert _check(artifact_share, {"url": "mailto:a@b.c"}).status_code == 400


def test_inline_share_link_check_uses_the_source_bookmark(public_case):
    _, root, _, _ = public_case
    suffix = 'api/inline-artifacts/public-root/widget/link-check/'
    payload = orjson.dumps({'url': 'https://github.com/pulls'})
    def call():
        return orjson.loads(request(public_case, suffix, 'post', data=payload, content_type='application/json').content)
    assert call() == {'allowed': False}  # no bookmark: nothing allowed
    ArtifactBookmark.objects.create(session=root, project=root.project, relative_path='inline-artifacts/widget/index.html',
                                    allowed_hosts={'https://github.com:443': {'kind': 'public'}},
                                    link_allowed_hosts={'https://github.com:443': {}})
    assert call() == {'allowed': True}
